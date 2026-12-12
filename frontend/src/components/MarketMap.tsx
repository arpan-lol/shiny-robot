import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import {
  cityLabel, findNearbyCities, isValidRadius, loadMapData, searchCities,
  SLIDER_MAX_KM, SLIDER_MIN_KM, type City, type NearbyCity,
} from "../lib/geography";
import { drawMap, mapProjection, mapViewport, positionNearbyLabels, projectedBoundaries, type Boundaries, type Size } from "../lib/market-map";
import "./market-map.css";

interface CitySearchProps {
  location: string;
  city: City | null;
  onLocationChange: (value: string) => void;
  onCityChange: (value: City | null) => void;
  disabled?: boolean;
}

export function CitySearch({ location, city, onLocationChange, onCityChange, disabled }: CitySearchProps) {
  const inputId = useId();
  const listId = `${inputId}-suggestions`;
  const listRef = useRef<HTMLDivElement>(null);
  const rulerRef = useRef<HTMLSpanElement>(null);
  const [focused, setFocused] = useState(false);
  const [search, setSearch] = useState<{ text: string; matches: City[]; error?: boolean }>();
  const [activeIndex, setActiveIndex] = useState(-1);
  const [scrollTop, setScrollTop] = useState(0);
  const [rowHeight, setRowHeight] = useState(0);
  const [listHeight, setListHeight] = useState(0);
  const [scrollRange, setScrollRange] = useState(0);
  const query = location.trim();
  const searching = focused && Boolean(query) && !city && !disabled;
  const matches = search?.text === query ? search.matches : [];
  const expanded = searching && matches.length > 0;

  useEffect(() => {
    if (!searching) return;
    let active = true;
    searchCities(query).then(
      (matches) => { if (active) setSearch({ text: query, matches }); },
      () => { if (active) setSearch({ text: query, matches: [], error: true }); },
    );
    return () => { active = false; };
  }, [query, searching]);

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

  function choose(place: City) {
    onLocationChange(place.name);
    onCityChange(place);
    setFocused(false);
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
    <div className="market-city-field">
      <label htmlFor={inputId}>Location</label>
      <input
        id={inputId}
        role="combobox"
        autoComplete="off"
        placeholder="City or postal code"
        aria-autocomplete="list"
        aria-expanded={expanded}
        aria-controls={expanded ? listId : undefined}
        aria-activedescendant={expanded && activeVisible ? `${listId}-${activeIndex}` : undefined}
        disabled={disabled}
        value={location}
        onFocus={() => { setFocused(true); setScrollTop(0); }}
        onBlur={() => { setFocused(false); setActiveIndex(-1); }}
        onKeyDown={onKeyDown}
        onChange={(event) => {
          onLocationChange(event.currentTarget.value);
          onCityChange(null);
          setFocused(true);
          setActiveIndex(-1);
          setScrollTop(0);
          if (listRef.current) listRef.current.scrollTop = 0;
        }}
      />
      {city && <span className="market-city-context">{cityLabel(city)}</span>}
      {expanded && (
        <div id={listId} role="listbox" aria-label="City suggestions" className="market-city-list"
          ref={listRef} onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}>
          <span className="market-city-ruler" ref={rulerRef} aria-hidden="true" />
          <div role="presentation" style={{ height: matches.length * rowHeight }}>
            {matches.slice(start, end).map((place, index) => {
              const optionIndex = start + index;
              return (
                <div
                  key={place.id} id={`${listId}-${optionIndex}`} role="option"
                  aria-selected={activeIndex === optionIndex} aria-posinset={optionIndex + 1} aria-setsize={matches.length}
                  className="market-city-option" style={{ top: optionIndex * rowHeight + scrollTop - logicalScrollTop }}
                  onPointerDown={(event) => event.preventDefault()}
                  onClick={() => choose(place)}
                >
                  <span>{place.name}</span>
                  <small>{cityLabel(place)}</small>
                </div>
              );
            })}
          </div>
        </div>
      )}
      {searching && search?.text === query && search.error && (
        <span className="market-city-context" role="status">City lookup is unavailable. You can still use the typed location.</span>
      )}
      {searching && search?.text === query && !search.error && !matches.length && (
        <span className="market-city-context" role="status">No matching city. You can still use the typed location.</span>
      )}
    </div>
  );
}

interface RadiusControlProps {
  radiusKm: string;
  onRadiusChange: (value: string) => void;
  disabled?: boolean;
}

export function RadiusControl({ radiusKm, onRadiusChange, disabled }: RadiusControlProps) {
  const id = useId();
  const valid = isValidRadius(radiusKm);
  const sliderValue = valid ? Math.min(Number(radiusKm), SLIDER_MAX_KM) : SLIDER_MIN_KM;
  return (
    <div className="market-radius">
      <div className="market-radius-heading">
        <label htmlFor={id}>Search radius</label>
        <div className="market-radius-number">
          <input id={id} type="text" inputMode="numeric" aria-label="Search radius in kilometers"
            aria-invalid={!disabled && !valid} aria-describedby={!disabled && !valid ? `${id}-hint` : undefined}
            disabled={disabled} value={radiusKm} onChange={(event) => onRadiusChange(event.currentTarget.value)} />
          <span aria-hidden="true">km</span>
        </div>
      </div>
      <input className="market-radius-slider" type="range" min={SLIDER_MIN_KM} max={SLIDER_MAX_KM} step="1"
        value={sliderValue} disabled={disabled} aria-label="Search radius slider in kilometers"
        onChange={(event) => onRadiusChange(event.currentTarget.value)} />
      {!disabled && !valid && <span id={`${id}-hint`} className="market-city-context" role="status">Enter a positive whole number.</span>}
    </div>
  );
}

interface MarketMapProps {
  city: City | null;
  radiusKm: string;
}

export function MarketMap({ city, radiusKm }: MarketMapProps) {
  const ref = useRef<HTMLCanvasElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<Size>({ width: 0, height: 0 });
  const [overview, setOverview] = useState<Boundaries>();
  const [detail, setDetail] = useState<Boundaries>();
  const [nearby, setNearby] = useState<{ cityId: number; radius: string; places: NearbyCity[]; error?: boolean }>();
  const [mapError, setMapError] = useState(false);
  const hasCity = Boolean(city);
  const radius = isValidRadius(radiusKm) ? Number(radiusKm) : 0;
  const viewport = useMemo(() => mapViewport(size, city ? radius : null), [size, city, radius]);
  const project = useMemo(() => mapProjection(city), [city]);
  const boundaries = city ? detail ?? overview : overview;
  const path = useMemo(() => boundaries ? projectedBoundaries(boundaries, project) : null, [boundaries, project]);
  const currentNearby = nearby?.cityId === city?.id && nearby?.radius === radiusKm ? nearby : undefined;

  useEffect(() => {
    let active = true;
    loadMapData<Boundaries>("boundaries-110m.json.gz").then(
      (value) => { if (active) setOverview(value); },
      () => { if (active) setMapError(true); },
    );
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!hasCity || detail) return;
    let active = true;
    loadMapData<Boundaries>("boundaries-10m.json.gz").then(
      (value) => { if (active) setDetail(value); },
      () => { if (active) setMapError(true); },
    );
    return () => { active = false; };
  }, [hasCity, detail]);

  useEffect(() => {
    if (!city) return;
    let active = true;
    findNearbyCities(city, radiusKm).then(
      (places) => { if (active) setNearby({ cityId: city.id, radius: radiusKm, places }); },
      () => { if (active) setNearby({ cityId: city.id, radius: radiusKm, places: [], error: true }); },
    );
    return () => { active = false; };
  }, [city, radiusKm]);

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setSize({ width: entry.contentRect.width, height: entry.contentRect.height });
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (ref.current && size.width && size.height) drawMap(ref.current, size, path, viewport);
  }, [size, path, viewport]);

  useLayoutEffect(() => {
    if (stage.current && currentNearby?.places.length) positionNearbyLabels(stage.current);
  }, [currentNearby, size]);

  const distanceFormat = useMemo(() => new Intl.NumberFormat(undefined, { maximumFractionDigits: 1 }), []);

  return (
    <figure className="market-map">
      <div className="market-map-stage" ref={stage}>
        <canvas ref={ref} aria-hidden="true" />
        {city && size.width > 0 && (
          <div className="market-map-marker market-map-marker-center" aria-hidden="true">
            <span className="market-map-pin" />
            <span className="market-map-label">{city.name}</span>
          </div>
        )}
        {size.width > 0 && currentNearby?.places.map((place) => {
          const { x, y } = viewport.position(project(place.longitude, place.latitude));
          return (
            <div className="market-map-marker market-map-marker-nearby" aria-hidden="true" key={place.id}
              style={{ left: x, top: y }}>
              <span className="market-map-dot" />
              <span className="market-map-label">{place.name}</span>
            </div>
          );
        })}
        <div className="market-map-attribution">
          <a href="https://www.geonames.org/" target="_blank" rel="noreferrer">GeoNames</a>
          <a href="https://creativecommons.org/licenses/by/4.0/" target="_blank" rel="noreferrer"
            aria-label="GeoNames data license, Creative Commons Attribution 4.0">CC BY 4.0</a>
          <span aria-hidden="true">·</span>
          <a href="https://www.naturalearthdata.com/" target="_blank" rel="noreferrer">Natural Earth</a>
        </div>
      </div>
      <figcaption className="market-map-caption">
        {!city && <span>Select a city to preview its search area.</span>}
        {city && <span>{cityLabel(city)}{radius > 0 && ` · ${radiusKm} km radius`}</span>}
        {Boolean(currentNearby?.places.length) && (
          <ul aria-label="Nearby cities included in the search">
            {currentNearby?.places.map((place) => (
              <li key={place.id}><strong>{place.name}</strong> included · {distanceFormat.format(place.distanceKm)} km from center</li>
            ))}
          </ul>
        )}
        {mapError && <span role="status">Some map boundaries could not be loaded.</span>}
        {currentNearby?.error && <span role="status">Nearby cities could not be loaded.</span>}
      </figcaption>
    </figure>
  );
}
