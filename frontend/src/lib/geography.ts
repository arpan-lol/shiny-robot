export interface City {
  id: number;
  name: string;
  region: string;
  country: string;
  latitude: number;
  longitude: number;
  population: number;
}

export type NearbyCity = City & { distanceKm: number };
type CityRow = [number, string, string, string, number, number, number];
type SearchRow = [...CityRow, string];
type Catalogue = { countries: Record<string, string>; buckets: string[] };

export const DEFAULT_RADIUS_KM = "5";
export const SLIDER_MIN_KM = 1;
export const SLIDER_MAX_KM = 100;
export const NEARBY_EXTENSION_KM = 5;
// IUGG mean Earth radius, used for the spherical distance and map projection.
export const EARTH_RADIUS_KM = 6371.0088;
export const MAX_GEODESIC_DISTANCE_KM = Math.PI * EARTH_RADIUS_KM;

const radians = Math.PI / 180;
const regionNames = new Intl.DisplayNames(undefined, { type: "region" });
const dataUrl = `${import.meta.env.BASE_URL.replace(/\/$/, "")}/geodata`;

let catalogueRequest: Promise<Catalogue> | undefined;
let majorCitiesRequest: Promise<Record<string, CityRow[]>> | undefined;
let currentBucket: { key: string; request: Promise<SearchRow[]> } | undefined;

export function isValidRadius(value: string): boolean {
  return /^\d+$/.test(value) && /[1-9]/.test(value);
}

function unpackCity(row: CityRow): City {
  const [id, name, region, country, latitude, longitude, population] = row;
  return { id, name, region, country, latitude, longitude, population };
}

export function cityLabel(city: City): string {
  return [city.name, city.region !== city.name ? city.region : "", regionNames.of(city.country)]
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

export async function searchCities(text: string): Promise<City[]> {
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
  if (!catalogue.buckets.includes(key)) return [];

  if (currentBucket?.key !== key) {
    const request = loadMapData<SearchRow[]>(`search/${key}.json.gz`).catch((error: unknown) => {
      if (currentBucket?.request === request) currentBucket = undefined;
      throw error;
    });
    currentBucket = { key, request };
  }

  const exact: City[] = [];
  const prefixes: City[] = [];
  for (const row of await currentBucket.request) {
    const names = [normalizeName(row[1]), normalizeName(row[7])];
    if (!names.some((name) => name.startsWith(query))) continue;
    if (area.length) {
      const location = normalizeName(`${row[2]} ${catalogue.countries[row[3]]} ${row[3]}`);
      if (!area.every((part) => location.includes(part))) continue;
    }
    const matches = names.includes(query) ? exact : prefixes;
    matches.push(unpackCity(row.slice(0, 7) as CityRow));
  }
  return exact.concat(prefixes);
}

export function greatCircleKm(a: City, b: City): number {
  const aLat = a.latitude * radians;
  const bLat = b.latitude * radians;
  const latTerm = Math.sin((bLat - aLat) / 2);
  const lonTerm = Math.sin((b.longitude - a.longitude) * radians / 2);
  const haversine = latTerm ** 2 + Math.cos(aLat) * Math.cos(bLat) * lonTerm ** 2;
  return 2 * EARTH_RADIUS_KM * Math.asin(Math.sqrt(Math.min(1, haversine)));
}

export async function findNearbyCities(city: City, radiusKm: string): Promise<NearbyCity[]> {
  if (!isValidRadius(radiusKm)) return [];
  const radius = Number(radiusKm);
  if (radius >= MAX_GEODESIC_DISTANCE_KM) return [];

  majorCitiesRequest ??= loadMapData<Record<string, CityRow[]>>("major-cities.json.gz")
    .catch((error: unknown) => {
      majorCitiesRequest = undefined;
      throw error;
    });
  const country = (await majorCitiesRequest)[city.country] ?? [];
  return country.map(unpackCity)
    .filter((candidate) => candidate.id !== city.id)
    .map((candidate) => ({ ...candidate, distanceKm: greatCircleKm(city, candidate) }))
    .filter(({ distanceKm }) => distanceKm > radius && distanceKm <= radius + NEARBY_EXTENSION_KM)
    .sort((a, b) => a.distanceKm - b.distanceKm);
}
