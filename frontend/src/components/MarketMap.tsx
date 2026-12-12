import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { locationContext, loadMapData, searchLocations, type GeoLocation } from "../lib/geography";
import { constrainCamera, drawMap, fitCamera, mapPath, moveCamera, selectionBounds, type Basemap, type Boundaries, type Camera, type Point, type Size } from "../lib/market-map";
import "./market-map.css";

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

function relativePoint(element: HTMLElement, clientX: number, clientY: number): Point {
  const rect = element.getBoundingClientRect();
  return { x: clientX - rect.left, y: clientY - rect.top };
}

function gesture(points: Map<number, Point>) {
  const [first, second] = points.values();
  if (!second) return { center: first, span: 0 };
  return {
    center: { x: (first.x + second.x) / 2, y: (first.y + second.y) / 2 },
    span: Math.hypot(first.x - second.x, first.y - second.y),
  };
}

export function MarketMap({ selectedLocations }: { selectedLocations: GeoLocation[] }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const camera = useRef<Camera | undefined>(undefined);
  const frame = useRef(0);
  const pointers = useRef(new Map<number, Point>());
  const [size, setSize] = useState<Size>({ width: 0, height: 0 });
  const [world, setWorld] = useState<Basemap>();
  const [mapUnavailable, setMapUnavailable] = useState(false);
  const [regions, setRegions] = useState(() => new Map<string, Map<string, Path2D>>());
  const regionRequests = useRef(new Set<string>());
  const land = useMemo(() => world ? mapPath(world.land) : null, [world]);

  useEffect(() => {
    let active = true;
    loadMapData<Basemap>("world.json.gz").then(
      (data) => { if (active) setWorld(data); },
      () => { if (active) setMapUnavailable(true); },
    );
    return () => { active = false; };
  }, []);

  useEffect(() => {
    for (const country of new Set(["IN", ...selectedLocations.map((place) => place.country)])) {
      if (regionRequests.current.has(country)) continue;
      regionRequests.current.add(country);
      loadMapData<Record<string, Boundaries>>(`states/${country}.json.gz`).then((states) => {
        const paths = new Map(Object.entries(states).map(([id, boundaries]) => [id, mapPath(boundaries)]));
        setRegions((previous) => new Map(previous).set(country, paths));
      }, () => { regionRequests.current.delete(country); });
    }
  }, [selectedLocations]);

  useEffect(() => {
    if (!canvas.current) return;
    const observer = new ResizeObserver(([entry]) => {
      if (!entry) return;
      const { width, height } = entry.contentRect;
      setSize({ width, height });
    });
    observer.observe(canvas.current);
    return () => observer.disconnect();
  }, []);

  function redraw() {
    if (frame.current) cancelAnimationFrame(frame.current);
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      if (canvas.current && camera.current && size.width && size.height) {
        drawMap(canvas.current, size, camera.current, land, regions, selectedLocations);
      }
    });
  }

  useLayoutEffect(() => {
    if (!world || !size.width || !size.height) return;
    const bounds = selectedLocations.length ? selectionBounds(selectedLocations) : world.india;
    camera.current = fitCamera(bounds, size, camera.current?.scale);
  }, [world, size, selectedLocations]);

  useEffect(() => {
    redraw();
    return () => { if (frame.current) cancelAnimationFrame(frame.current); };
  });

  function move(from: Point, to: Point, factor = 1) {
    if (!camera.current) return;
    camera.current = moveCamera(camera.current, size, from, to, factor);
    redraw();
  }

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    const onWheel = (event: WheelEvent) => {
      if (!camera.current || !size.height) return;
      event.preventDefault();
      const anchor = relativePoint(element, event.clientX, event.clientY);
      const unit = event.deltaMode === WheelEvent.DOM_DELTA_PAGE ? size.height
        : event.deltaMode === WheelEvent.DOM_DELTA_LINE ? parseFloat(getComputedStyle(element).fontSize) : 1;
      move(anchor, anchor, Math.exp(-event.deltaY * unit / size.height));
    };
    element.addEventListener("wheel", onWheel, { passive: false });
    return () => element.removeEventListener("wheel", onWheel);
  });

  function beginPan(event: PointerEvent<HTMLCanvasElement>) {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    pointers.current.set(event.pointerId, relativePoint(event.currentTarget, event.clientX, event.clientY));
  }

  function drag(event: PointerEvent<HTMLCanvasElement>) {
    if (!pointers.current.has(event.pointerId)) return;
    const before = gesture(pointers.current);
    pointers.current.set(event.pointerId, relativePoint(event.currentTarget, event.clientX, event.clientY));
    const after = gesture(pointers.current);
    move(before.center, after.center, before.span && after.span ? after.span / before.span : 1);
  }

  function release(event: PointerEvent<HTMLCanvasElement>) {
    pointers.current.delete(event.pointerId);
  }

  function onMapKey(event: KeyboardEvent<HTMLCanvasElement>) {
    if (!camera.current || !world) return;
    const center = { x: size.width / 2, y: size.height / 2 };
    const step = Math.sqrt(Math.min(size.width, size.height));
    const offset = { ArrowUp: [0, step], ArrowDown: [0, -step], ArrowLeft: [step, 0], ArrowRight: [-step, 0] }[event.key];
    if (offset) move(center, { x: center.x + offset[0], y: center.y + offset[1] });
    else if (event.key === "+" || event.key === "=") move(center, center, Math.SQRT2);
    else if (event.key === "-") move(center, center, Math.SQRT1_2);
    else if (event.key === "Home") {
      const bounds = selectedLocations.length ? selectionBounds(selectedLocations) : world.india;
      camera.current = constrainCamera(fitCamera(bounds, size, camera.current.scale), size);
      redraw();
    } else return;
    event.preventDefault();
  }

  return (
    <figure className="market-map">
      <canvas ref={canvas} tabIndex={0} aria-label="Location map. Use arrow keys to pan, plus or minus to zoom, and Home to recenter."
        onPointerDown={beginPan} onPointerMove={drag} onPointerUp={release} onPointerCancel={release}
        onLostPointerCapture={release} onKeyDown={onMapKey} />
      {mapUnavailable && <span className="market-map-status" role="status">Map boundaries are temporarily unavailable.</span>}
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
