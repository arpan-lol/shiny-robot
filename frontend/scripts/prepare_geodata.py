"""Prepare the local basemap and populated-place catalogue used by the scout."""

import argparse
from contextlib import closing
import gzip
import io
import itertools
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unicodedata
from urllib.request import urlretrieve
from zipfile import ZipFile


GEONAMES = "https://download.geonames.org/export/dump"
NATURAL_EARTH = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.1/geojson"
)
OUTPUT = Path(__file__).resolve().parents[1] / "public" / "geodata"


def download(cache, base, name):
    target = cache / name
    if target.is_file():
        return target
    temporary = target.with_suffix(f"{target.suffix}.download")
    print(f"Downloading {name}", flush=True)
    urlretrieve(f"{base}/{name}", temporary)
    temporary.replace(target)
    return target


def write_json(target, value):
    target.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")), "utf-8")


def write_gzip(target, value):
    with gzip.open(target, "wt", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, separators=(",", ":"))


def read_features(cache, name):
    return json.loads(download(cache, NATURAL_EARTH, name).read_text("utf-8"))["features"]


def polygons_of(feature):
    geometry = feature["geometry"]
    if geometry["type"] == "Polygon":
        return [geometry["coordinates"]]
    return geometry["coordinates"]


def bounds_of(polygons):
    west, south, east, north = 180, 90, -180, -90
    for polygon in polygons:
        for ring in polygon:
            for x, y in ring:
                west, south, east, north = min(west, x), min(south, y), max(east, x), max(north, y)
    return [west, south, east, north]


def build_basemap(cache, destination):
    features = read_features(cache, "ne_10m_admin_0_countries.geojson")
    india = next(feature for feature in features if feature["properties"]["ADM0_A3"].upper() == "IND")
    write_gzip(destination / "world.json.gz", {
        "land": list(itertools.chain.from_iterable(map(polygons_of, features))),
        "india": bounds_of(polygons_of(india)),
    })

    states = []
    by_country = {}
    for feature in read_features(cache, "ne_10m_admin_1_states_provinces.geojson"):
        p = feature["properties"]
        country, state_id = p["iso_a2"], p["adm1_code"]
        if not country or len(country) != 2 or not country.isalpha() or not p["name"]:
            continue
        polygons = polygons_of(feature)
        by_country.setdefault(country, {})[state_id] = polygons
        names = {p[key] for key in ("name_en", "name", "gn_name") if p[key]}
        names.update((p["name_alt"] or "").split("|"))
        name = p["name_en"] or p["name"]
        states.append([state_id, name, country, p["latitude"], p["longitude"],
                       bounds_of(polygons), sorted(names - {""})])
    shapes = destination / "states"
    shapes.mkdir()
    for country, boundaries in by_country.items():
        write_gzip(shapes / f"{country}.json.gz", boundaries)
    write_gzip(destination / "states.json.gz", states)


def initial(name):
    normalized = unicodedata.normalize("NFKD", name.lower())
    return next((character for character in normalized if character.isalnum()), "")


def tsv(source):
    return (row.rstrip("\r\n").split("\t") for row in source if not row.startswith("#"))


def build_catalogue(cache, destination, temp):
    with download(cache, GEONAMES, "admin1CodesASCII.txt").open(encoding="utf-8") as source:
        regions = {row[0]: row[1] for row in tsv(source)}
    with download(cache, GEONAMES, "countryInfo.txt").open(encoding="utf-8") as source:
        countries = {row[0]: row[4] for row in tsv(source) if len(row) > 4}

    archive = download(cache, GEONAMES, "allCountries.zip")
    def entries():
        with ZipFile(archive) as package, package.open("allCountries.txt") as file:
            for row in tsv(io.TextIOWrapper(file, "utf-8")):
                if len(row) < 19 or row[6] != "P" or row[8] not in countries:
                    continue
                city_id = int(row[0])
                name, ascii_name, country = row[1], row[2], row[8]
                population = int(row[14] or 0)
                city = [city_id, name, regions.get(f"{country}.{row[10]}", ""), country,
                        float(row[4]), float(row[5]), population]
                keys = {initial(name), initial(ascii_name)} - {""}
                entry = json.dumps([*city, ascii_name], ensure_ascii=False, separators=(",", ":"))
                for key in keys:
                    yield key, population, city_id, entry

    search_root = destination / "search"
    search_root.mkdir()
    buckets = []
    with closing(sqlite3.connect(temp / "catalogue.sqlite3")) as database:
        database.execute("CREATE TABLE entries (initial TEXT, population INTEGER, id INTEGER, entry TEXT)")
        database.executemany("INSERT INTO entries VALUES (?, ?, ?, ?)", entries())
        print("Sorting populated places into searchable shards", flush=True)
        rows = database.execute("SELECT initial, entry FROM entries ORDER BY initial, population DESC, id")
        for key, entries_by_key in itertools.groupby(rows, key=lambda row: row[0]):
            bucket = format(ord(key), "x")
            buckets.append(bucket)
            with gzip.open(search_root / f"{bucket}.json.gz", "wt", encoding="utf-8") as stream:
                stream.write("[")
                _, first = next(entries_by_key)
                stream.write(first)
                for _, entry in entries_by_key:
                    stream.write(",")
                    stream.write(entry)
                stream.write("]")

    write_json(destination / "catalogue.json", {"countries": countries, "buckets": buckets})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, help="Directory for reusable source downloads")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="talent-market-scout-geodata-") as temporary:
        temp = Path(temporary)
        cache = args.cache or temp / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        staging = temp / "generated"
        staging.mkdir()
        build_basemap(cache, staging)
        build_catalogue(cache, staging, temp)
        shutil.copytree(staging, OUTPUT, dirs_exist_ok=True)
        size = sum(path.stat().st_size for path in staging.rglob("*") if path.is_file())
        print(f"Wrote {size / 1024**2:.1f} MiB of data to {OUTPUT}")


if __name__ == "__main__":
    main()
