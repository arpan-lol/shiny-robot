import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { locationContext, loadMapData, searchLocations, type GeoLocation } from "../lib/geography";
import { Map as MapLibreMap, setWorkerUrl, type GeoJSONSource, type MapLayerMouseEvent } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import "./market-map.css";

setWorkerUrl(new URL("maplibre-gl/dist/maplibre-gl-worker.mjs", import.meta.url).toString());

interface LocationSearchProps {
  query: string;
  onQueryChange: (value: string) => void;
  selectedLocations: GeoLocation[];
  onSelectionChange: (value: GeoLocation[]) => void;
  disabled?: boolean;
}

export function LocationSearch({ query, onQueryChange, selectedLocations, onSelectionChange, disabled }: LocationSearchProps) {
  const inputId = useId();
  const listId = `${inputId}-suggestions`;
  const listRef = useRef<HTMLUListElement>(null);
  const rulerRef = useRef<HTMLSpanElement>(null);
  const [focused, setFocused] = useState(false);
  const [search, setSearch] = useState<{ text: string; matches: GeoLocation[]; error?: boolean }>();
  const [activeIndex, setActiveIndex] = useState(-1);
  const [scrollTop, setScrollTop] = useState(0);
  const [rowHeight, setRowHeight] = useState(0);
  const [listHeight, setListHeight] = useState(0);
  const [scrollRange, setScrollRange] = useState(0);
  const text = query.trim();
  const searching = focused && Boolean(text) && !disabled;
  const matches = useMemo(() => {
    if (search?.text !== text) return [];
    const selected = new Set(selectedLocations.map(({ id }) => id));
    return search.matches.filter(({ id }) => !selected.has(id));
  }, [search, selectedLocations, text]);
  const expanded = searching && matches.length > 0;

  useEffect(() => {
    if (!searching) return;
    let active = true;
    searchLocations(text).then(
      (matches) => { if (active) setSearch({ text, matches }); },
      () => { if (active) setSearch({ text, matches: [], error: true }); },
    );
    return () => { active = false; };
  }, [text, searching]);

  useLayoutEffect(() => {
    const list = listRef.current;
    const ruler = rulerRef.current;
    if (!expanded || !list || !ruler) return;
    const measure = () => {
      setRowHeight(ruler.getBoundingClientRect().height);
      setListHeight(list.clientHeight);
      setScrollRange(Math.max(0, list.scrollHeight - list.clientHeight));
    };
    const observer = new ResizeObserver(measure);
    observer.observe(list);
    observer.observe(ruler);
    measure();
    return () => observer.disconnect();
  }, [expanded, matches.length, rowHeight]);

  // Browsers can clamp very tall scroll containers. Map actual scroll travel to every matching row.
  const logicalRange = Math.max(0, matches.length * rowHeight - listHeight);
  const logicalScrollTop = scrollRange ? (scrollTop / scrollRange) * logicalRange : 0;

  function choose(place: GeoLocation) {
    onQueryChange("");
    onSelectionChange([...selectedLocations, place]);
    setActiveIndex(-1);
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "Escape") {
      setFocused(false);
      setActiveIndex(-1);
      return;
    }
    if (event.key === "Enter" && expanded && matches[activeIndex]) {
      event.preventDefault();
      choose(matches[activeIndex]);
      return;
    }
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    setFocused(true);
    if (!expanded) return;
    event.preventDefault();
    const next = event.key === "ArrowDown"
      ? Math.min(matches.length - 1, activeIndex + 1)
      : activeIndex < 0 ? matches.length - 1 : Math.max(0, activeIndex - 1);
    setActiveIndex(next);
    const list = listRef.current;
    if (!list || !rowHeight) return;
    const top = next * rowHeight;
    const target = Math.min(top, Math.max(logicalScrollTop, top + rowHeight - listHeight));
    if (logicalRange > 0) list.scrollTop = (target / logicalRange) * scrollRange;
    setScrollTop(list.scrollTop);
  }

  const start = rowHeight ? Math.floor(logicalScrollTop / rowHeight) : 0;
  const end = rowHeight ? Math.ceil((logicalScrollTop + listHeight) / rowHeight) : 0;
  const activeVisible = activeIndex >= start && activeIndex < end && activeIndex < matches.length;

  return (
    <fieldset className="market-city-field" disabled={disabled}>
      <label htmlFor={inputId}>Locations</label>
      <input
        id={inputId}
        role="combobox"
        autoComplete="off"
        placeholder="Search cities or states"
        aria-autocomplete="list"
        aria-expanded={expanded}
        aria-controls={expanded ? listId : undefined}
        aria-activedescendant={expanded && activeVisible ? `${listId}-${activeIndex}` : undefined}
        disabled={disabled}
        value={query}
        onFocus={() => { setFocused(true); setScrollTop(0); }}
        onBlur={() => { setFocused(false); setActiveIndex(-1); }}
        onKeyDown={onKeyDown}
        onChange={(event) => {
          onQueryChange(event.currentTarget.value);
          setFocused(true);
          setActiveIndex(-1);
          setScrollTop(0);
          if (listRef.current) listRef.current.scrollTop = 0;
        }}
      />
      {expanded && (
        <ul id={listId} role="listbox" aria-label="Location suggestions" className="market-city-list"
          ref={listRef} onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}>
          <li role="presentation" aria-hidden="true" style={{ height: matches.length * rowHeight }}>
            <span className="market-city-ruler" ref={rulerRef} />
          </li>
            {matches.slice(start, end).map((place, index) => {
              const optionIndex = start + index;
              return (
                <li
                  key={place.id} id={`${listId}-${optionIndex}`} role="option"
                  aria-selected={activeIndex === optionIndex} aria-posinset={optionIndex + 1} aria-setsize={matches.length}
                  className="market-city-option" style={{ top: optionIndex * rowHeight + scrollTop - logicalScrollTop }}
                  onPointerDown={(event) => event.preventDefault()}
                  onClick={() => choose(place)}
                >
                  <span>{place.name}</span>
                  <small>{locationContext(place)}</small>
                </li>
              );
            })}
        </ul>
      )}
      {selectedLocations.length > 0 && (
        <ul className="market-selected-locations" aria-label="Selected locations">
          {selectedLocations.map((place) => (
            <li key={place.id}>
              <button type="button" aria-label={`Remove ${place.name}, ${locationContext(place)}`}
                onClick={() => onSelectionChange(selectedLocations.filter(({ id }) => id !== place.id))}>
                {place.name} <span aria-hidden="true">×</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {searching && search?.text === text && search.error && (
        <span className="market-city-context" role="status">Location lookup is temporarily unavailable.</span>
      )}
      {searching && search?.text === text && !search.error && !matches.length && (
        <span className="market-city-context" role="status">No more matching cities or states.</span>
      )}
    </fieldset>
  );
}

type StateRow = [string, string, string, number, number, [number, number, number, number], string[]];
type StateShape = number[][][][];
type FeatureCollection = Parameters<GeoJSONSource["setData"]>[0];

const STYLE_URL = "https://tiles.openfreemap.org/styles/liberty";
const STATE_LAYER = "local-state-fill";
const CITY_LAYERS = ["label_city", "label_city_capital", "label_town", "label_village"];
const MAP_PLACEHOLDER: FeatureCollection = { type: "FeatureCollection", features: [] };

function normalized(value: string) {
  return value.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

function placeBounds(locations: GeoLocation[]) {
  return locations.reduce<[number, number, number, number]>((bounds, place) => {
    const [west, south, east, north] = place.bounds ?? [place.longitude, place.latitude, place.longitude, place.latitude];
    return [Math.min(bounds[0], west), Math.min(bounds[1], south), Math.max(bounds[2], east), Math.max(bounds[3], north)];
  }, [180, 90, -180, -90]);
}

function selectedCityData(locations: GeoLocation[]): FeatureCollection {
  return {
    type: "FeatureCollection",
    features: locations.filter(({ kind }) => kind === "city").map((place) => ({
      type: "Feature" as const,
      properties: { id: place.id },
      geometry: { type: "Point" as const, coordinates: [place.longitude, place.latitude] as [number, number] },
    })),
  } as FeatureCollection;
}

export function MarketMap({
  selectedLocations,
  onSelectionChange,
}: {
  selectedLocations: GeoLocation[];
  onSelectionChange: (locations: GeoLocation[]) => void;
}) {
  const host = useRef<HTMLElement>(null);
  const map = useRef<MapLibreMap | undefined>(undefined);
  const selectedRef = useRef(selectedLocations);
  const selectionHandler = useRef(onSelectionChange);
  const stateRows = useRef<StateRow[]>([]);
  const stateShapes = useRef(new Map<string, Record<string, StateShape>>());
  const pendingCountries = useRef(new Set<string>());
  const [mapReady, setMapReady] = useState(false);
  const [mapUnavailable, setMapUnavailable] = useState(false);
  const [lookupStatus, setLookupStatus] = useState("");
  const [ambiguous, setAmbiguous] = useState<GeoLocation[]>([]);

  useEffect(() => { selectedRef.current = selectedLocations; }, [selectedLocations]);
  useEffect(() => { selectionHandler.current = onSelectionChange; }, [onSelectionChange]);

  function stateFeatureCollection(): FeatureCollection {
    const selected = new Set(selectedRef.current.filter(({ kind }) => kind === "state").map(({ id }) => id));
    const features = stateRows.current.flatMap(([id, name, country, , , , aliases]) => {
      const coordinates = stateShapes.current.get(country)?.[id];
      if (!coordinates) return [];
      return [{
        type: "Feature" as const,
        id,
        properties: { id, name, country, selected: selected.has(id), aliases },
        geometry: { type: "MultiPolygon" as const, coordinates },
      }];
    });
    return { type: "FeatureCollection", features } as FeatureCollection;
  }

  function updateStateLayer() {
    const source = map.current?.getSource(STATE_LAYER) as GeoJSONSource | undefined;
    source?.setData(stateFeatureCollection());
  }

  function loadCountry(country: string) {
    if (pendingCountries.current.has(country) || stateShapes.current.has(country)) return;
    pendingCountries.current.add(country);
    loadMapData<Record<string, StateShape>>(`states/${country}.json.gz`).then((shapes) => {
      stateShapes.current.set(country, shapes);
      updateStateLayer();
    }).catch(() => {
      pendingCountries.current.delete(country);
    });
  }

  useEffect(() => {
    if (!host.current) return;
    let active = true;
    const instance = new MapLibreMap({
      container: host.current,
      style: STYLE_URL,
      center: [78.9, 20.6],
      zoom: 4,
      transformStyle: (_previous, next) => {
        delete next.glyphs;
        for (const layer of next.layers) {
          if (layer.type === "symbol" && layer.layout) layer.layout["text-font"] = ["Geist", "sans-serif"];
          if (layer.id === "background" && layer.type === "background") layer.paint = { ...layer.paint, "background-color": "#e6f1f1" };
          if (layer.id === "water" && layer.type === "fill") layer.paint = { ...layer.paint, "fill-color": "#d7e9eb" };
          if (layer.id === "landcover_wood" && layer.type === "fill") layer.paint = { ...layer.paint, "fill-color": "#e4eee3" };
        }
        return next;
      },
    });
    map.current = instance;

    instance.on("error", ({ error }) => {
      console.warn("Location map could not load a resource.", error.message);
      if (active && !instance.isStyleLoaded()) setMapUnavailable(true);
    });
    instance.on("load", () => {
      if (!active) return;
      setMapReady(true);
      setMapUnavailable(false);
      instance.addSource(STATE_LAYER, { type: "geojson", data: MAP_PLACEHOLDER });
      instance.addLayer({
        id: STATE_LAYER,
        type: "fill",
        source: STATE_LAYER,
        paint: {
          "fill-color": ["case", ["get", "selected"], "#98c5c4", "#f7fbf9"],
          "fill-opacity": ["case", ["get", "selected"], 0.65, 0.12],
          "fill-outline-color": ["case", ["get", "selected"], "#07515c", "#6c999d"],
        },
      }, "boundary_3");
      instance.addSource("selected-cities", { type: "geojson", data: selectedCityData(selectedRef.current) });
      instance.addLayer({
        id: "selected-city-circles",
        type: "circle",
        source: "selected-cities",
        paint: {
          "circle-radius": 8,
          "circle-color": "#07515c",
          "circle-stroke-color": "#ffffff",
          "circle-stroke-width": 2,
        },
      });
      loadMapData<StateRow[]>("states.json.gz").then((rows) => {
        if (!active) return;
        stateRows.current = rows;
        const bounds = selectedRef.current.length ? placeBounds(selectedRef.current) : undefined;
        if (bounds) instance.fitBounds([[bounds[0], bounds[1]], [bounds[2], bounds[3]]], { padding: 56 });
        else loadMapData<{ india: [number, number, number, number] }>("world.json.gz").then(({ india }) => {
          if (active && !selectedRef.current.length) instance.fitBounds([[india[0], india[1]], [india[2], india[3]]], { padding: 40 });
        }).catch(() => {});
        for (const country of new Set(["IN", ...selectedRef.current.map(({ country }) => country)])) loadCountry(country);
      }).catch(() => {
        if (active) setMapUnavailable(true);
      });
    });

    const resize = new ResizeObserver(([entry]) => {
      if (!entry) return;
      instance.resize();
      const height = entry.contentRect.height;
      if (height > 0) instance.setMinZoom(Math.log2(height / 512));
    });
    resize.observe(host.current);

    function select(place: GeoLocation) {
      const locations = selectedRef.current.some(({ id }) => id === place.id)
        ? selectedRef.current
        : [...selectedRef.current, place];
      selectionHandler.current(locations);
      setAmbiguous([]);
      setLookupStatus(`${place.name} selected.`);
    }

    function chooseExact(matches: GeoLocation[], kind: GeoLocation["kind"], name: string, coordinate?: [number, number]) {
      const exact = matches.filter((place) => place.kind === kind
        && (place.aliases ?? [place.name]).some((alias) => normalized(alias) === normalized(name)));
      if (exact.length === 1) {
        select(exact[0]);
      } else if (exact.length > 1) {
        const nearby = coordinate ? exact.filter((place) => place.bounds
          ? coordinate[0] >= place.bounds[0] && coordinate[0] <= place.bounds[2]
            && coordinate[1] >= place.bounds[1] && coordinate[1] <= place.bounds[3]
          : true) : exact;
        if (nearby.length === 1) select(nearby[0]);
        else {
          setAmbiguous(nearby.length ? nearby : exact);
          setLookupStatus(`More than one ${kind === "city" ? "city" : "state or province"} is named ${name}. Choose the matching location.`);
        }
      } else {
        setLookupStatus(`${name} is not in the local location catalogue. Search for it by name.`);
      }
    }

    function lookup(name: string, kind: GeoLocation["kind"], event: MapLayerMouseEvent) {
      searchLocations(name).then((matches) => {
        if (active) chooseExact(matches, kind, name, [event.lngLat.lng, event.lngLat.lat]);
      }).catch(() => {
        if (active) setLookupStatus("Location lookup is unavailable.");
      });
    }

    const onClick = (event: MapLayerMouseEvent) => {
      if (!instance.getLayer(STATE_LAYER)) return;
      const cityHits = instance.queryRenderedFeatures(event.point, { layers: CITY_LAYERS });
      const cityLabel = cityHits[0]?.properties;
      if (cityLabel) {
        const name = String(cityLabel.name_en ?? cityLabel["name:latin"] ?? cityLabel.name ?? "");
        if (name) {
          lookup(name, "city", event);
          return;
        }
      }
      const stateHits = instance.queryRenderedFeatures(event.point, { layers: [STATE_LAYER] });
      const localId = stateHits[0]?.properties?.id;
      if (typeof localId === "string") {
        const place = stateRows.current.find(([id]) => id === localId);
        if (place) {
          select({ id: place[0], kind: "state", name: place[1], country: place[2], region: "", latitude: place[3], longitude: place[4], bounds: place[5], aliases: place[6] });
          return;
        }
      }
      const stateHitsFromTiles = instance.queryRenderedFeatures(event.point, { layers: ["label_state"] });
      const stateLabel = stateHitsFromTiles[0]?.properties;
      if (stateLabel) {
        const name = String(stateLabel.name_en ?? stateLabel.name ?? "");
        if (name) {
          lookup(name, "state", event);
          return;
        }
      }

    };
    instance.on("click", onClick);
    const setPointer = (event: MapLayerMouseEvent) => {
      if (!instance.getLayer(STATE_LAYER)) return;
      const state = instance.queryRenderedFeatures(event.point, { layers: [STATE_LAYER, "label_state", ...CITY_LAYERS] }).length > 0;
      instance.getCanvas().style.cursor = state ? "pointer" : "";
    };
    instance.on("mousemove", setPointer);

    return () => {
      active = false;
      resize.disconnect();
      instance.remove();
      map.current = undefined;
    };
  }, []);

  useEffect(() => {
    const instance = map.current;
    if (!instance) return;
    if (instance.getSource("selected-cities")) {
      (instance.getSource("selected-cities") as GeoJSONSource).setData(selectedCityData(selectedLocations));
    }
    updateStateLayer();
    for (const country of new Set(["IN", ...selectedLocations.map((place) => place.country)])) loadCountry(country);
    if (!instance.getSource("selected-cities") || !selectedLocations.length) return;
    const bounds = placeBounds(selectedLocations);
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (selectedLocations.length === 1 && selectedLocations[0].kind === "city") {
      const center: [number, number] = [selectedLocations[0].longitude, selectedLocations[0].latitude];
      if (reducedMotion) instance.jumpTo({ center });
      else instance.flyTo({ center });
    } else {
      instance.fitBounds([[bounds[0], bounds[1]], [bounds[2], bounds[3]]], { padding: 56, animate: !reducedMotion });
    }
  }, [selectedLocations]);

  return (
    <figure className="market-map">
      <section ref={host} className="market-map-host" aria-label="Interactive location map" />
      {mapUnavailable && <span className="market-map-status" role="status">Map data is temporarily unavailable.</span>}
      {!mapReady && !mapUnavailable && <span className="market-map-status" role="status">Loading map…</span>}
      {lookupStatus && <span className="market-map-feedback" role="status">{lookupStatus}</span>}
      {ambiguous.length > 0 && <ul className="market-map-choices" aria-label="Matching locations">
        {ambiguous.map((place) => <li key={place.id}><button type="button" onClick={() => {
          const locations = selectedRef.current.some(({ id }) => id === place.id) ? selectedRef.current : [...selectedRef.current, place];
          onSelectionChange(locations);
          setAmbiguous([]);
          setLookupStatus(`${place.name} selected.`);
        }}>{place.name} <small>{locationContext(place)}</small></button></li>)}
      </ul>}
      <figcaption className="market-map-attribution">
        <a href="https://www.geonames.org/" target="_blank" rel="noreferrer">GeoNames</a>
        <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer"
          aria-label="GeoNames data license, Creative Commons Attribution 4.0">CC BY 4.0</a>
        <span aria-hidden="true">·</span>
        <a href="https://www.naturalearthdata.com/" target="_blank" rel="noreferrer">Natural Earth</a>
      </figcaption>
    </figure>
  );
}
