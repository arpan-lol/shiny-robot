export type Bounds = [west: number, south: number, east: number, north: number];

export interface GeoLocation {
  id: string;
  kind: "city" | "state";
  name: string;
  region: string;
  country: string;
  latitude: number;
  longitude: number;
  bounds?: Bounds;
  aliases?: string[];
}

type SearchRow = [number, string, string, string, number, number, number, string];
type StateRow = [string, string, string, number, number, Bounds, string[]];
type Catalogue = { countries: Record<string, string>; buckets: string[] };

const regionNames = new Intl.DisplayNames(undefined, { type: "region" });
const dataUrl = `${import.meta.env.BASE_URL.replace(/\/$/, "")}/geodata`;

let catalogueRequest: Promise<Catalogue> | undefined;
let statesRequest: Promise<StateRow[]> | undefined;
let currentBucket: { key: string; request: Promise<SearchRow[]> } | undefined;

function unpackCity(row: SearchRow): GeoLocation {
  const [id, name, region, country, latitude, longitude] = row;
  return { id: String(id), kind: "city", name, region, country, latitude, longitude, aliases: [name, row[7]] };
}

export function locationContext(place: GeoLocation): string {
  return [place.kind === "state" ? "State or province" : "City", place.region !== place.name ? place.region : "", regionNames.of(place.country)]
    .filter(Boolean).join(", ");
}

async function fetchLocal(path: string): Promise<Response> {
  const response = await fetch(`${dataUrl}/${path}`);
  if (!response.ok) throw new Error("Local geographic data could not be loaded");
  return response;
}

export async function loadMapData<T>(path: string): Promise<T> {
  const response = await fetchLocal(path);
  if (response.headers.get("content-encoding")?.toLowerCase().includes("gzip")) {
    return response.json() as Promise<T>;
  }
  if (!response.body) throw new Error("Local geographic data is empty");
  const decoded = response.body.pipeThrough(new DecompressionStream("gzip"));
  return new Response(decoded).json() as Promise<T>;
}

function normalizeName(value: string): string {
  return value.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "")
    .replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

export async function searchLocations(text: string): Promise<GeoLocation[]> {
  const [namePart, ...areaParts] = text.split(",");
  const query = normalizeName(namePart);
  const area = areaParts.map(normalizeName).filter(Boolean);
  const first = query.codePointAt(0);
  if (first === undefined) return [];

  catalogueRequest ??= fetchLocal("catalogue.json")
    .then((response) => response.json() as Promise<Catalogue>)
    .catch((error: unknown) => {
      catalogueRequest = undefined;
      throw error;
    });
  const catalogue = await catalogueRequest;
  const key = first.toString(16);
  let cities: Promise<SearchRow[]> | undefined;
  if (catalogue.buckets.includes(key)) {
    if (currentBucket?.key !== key) {
      const request = loadMapData<SearchRow[]>(`search/${key}.json.gz`).catch((error: unknown) => {
        if (currentBucket?.request === request) currentBucket = undefined;
        throw error;
      });
      currentBucket = { key, request };
    }
    cities = currentBucket.request;
  }
  statesRequest ??= loadMapData<StateRow[]>("states.json.gz").catch((error: unknown) => {
    statesRequest = undefined;
    throw error;
  });

  function areaMatches(country: string, region = "") {
    if (!area.length) return true;
    const label = normalizeName(`${region} ${catalogue.countries[country] ?? ""} ${country}`);
    return area.every((part) => label.includes(part));
  }

  const [states, cityRows] = await Promise.all([statesRequest, cities]);
  const exact: GeoLocation[] = [];
  const prefixes: GeoLocation[] = [];
  for (const [id, name, country, latitude, longitude, bounds, names] of states) {
    const normalized = names.map(normalizeName);
    if (!normalized.some((alias) => alias.startsWith(query)) || !areaMatches(country)) continue;
    const matches = normalized.includes(query) ? exact : prefixes;
    matches.push({ id, kind: "state", name, country, region: "", latitude, longitude, bounds, aliases: names });
  }
  for (const row of cityRows ?? []) {
    const names = [normalizeName(row[1]), normalizeName(row[7])];
    if (!names.some((name) => name.startsWith(query)) || !areaMatches(row[3], row[2])) continue;
    const matches = names.includes(query) ? exact : prefixes;
    matches.push(unpackCity(row));
  }
  return exact.concat(prefixes);
}
