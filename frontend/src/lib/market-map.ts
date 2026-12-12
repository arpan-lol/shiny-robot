import { EARTH_RADIUS_KM, MAX_GEODESIC_DISTANCE_KM, NEARBY_EXTENSION_KM, type City } from "./geography";

type LonLat = [number, number];
export type Boundaries = LonLat[][][];
export type Point = { x: number; y: number };
export type Size = { width: number; height: number };
export type Projection = (longitude: number, latitude: number) => Point;

const radians = Math.PI / 180;

export function mapProjection(city: City | null): Projection {
  if (!city) return (longitude, latitude) => ({ x: longitude, y: -latitude });
  const originLat = city.latitude * radians;
  const originSin = Math.sin(originLat);
  const originCos = Math.cos(originLat);
  // Azimuthal equidistant projection centred on the pin. Radial distance is in km.
  return (longitude, latitude) => {
    const lat = latitude * radians;
    const lonDifference = (longitude - city.longitude) * radians;
    const east = Math.cos(lat) * Math.sin(lonDifference);
    const north = originCos * Math.sin(lat) - originSin * Math.cos(lat) * Math.cos(lonDifference);
    const dot = originSin * Math.sin(lat) + originCos * Math.cos(lat) * Math.cos(lonDifference);
    const radius = EARTH_RADIUS_KM * Math.atan2(Math.hypot(east, north), dot);
    const bearing = Math.atan2(east, north);
    return { x: radius * Math.sin(bearing), y: -radius * Math.cos(bearing) };
  };
}

export function projectedBoundaries(boundaries: Boundaries, project: Projection): Path2D {
  const path = new Path2D();
  for (const polygon of boundaries) {
    for (const ring of polygon) {
      ring.forEach(([longitude, latitude], index) => {
        const { x, y } = project(longitude, latitude);
        if (index === 0) path.moveTo(x, y);
        else path.lineTo(x, y);
      });
      path.closePath();
    }
  }
  return path;
}

export function mapViewport(size: Size, radius: number | null) {
  const center = { x: size.width / 2, y: size.height / 2 };
  const scale = radius === null
    ? Math.min(size.width / 360, size.height / 180)
    : Math.min(size.width, size.height) * 0.37 / Math.min(radius + NEARBY_EXTENSION_KM, MAX_GEODESIC_DISTANCE_KM);
  return {
    center,
    scale,
    position: ({ x, y }: Point): Point => ({ x: center.x + scale * x, y: center.y + scale * y }),
    selection: radius === null ? 0 : Math.min(radius, MAX_GEODESIC_DISTANCE_KM) * scale,
  };
}

export function drawMap(
  canvas: HTMLCanvasElement, size: Size, path: Path2D | null, viewport: ReturnType<typeof mapViewport>,
) {
  const pixelRatio = window.devicePixelRatio;
  canvas.width = Math.round(size.width * pixelRatio);
  canvas.height = Math.round(size.height * pixelRatio);
  const context = canvas.getContext("2d");
  if (!context) return;
  const { center, scale } = viewport;
  context.scale(pixelRatio, pixelRatio);
  context.fillStyle = "#e6eef1";
  context.fillRect(0, 0, size.width, size.height);
  if (path) {
    context.save();
    context.translate(center.x, center.y);
    context.scale(scale, scale);
    context.fillStyle = "#f6f8f5";
    context.strokeStyle = "#b2c3c9";
    context.lineWidth = 1 / scale;
    context.fill(path, "evenodd");
    context.stroke(path);
    context.restore();
  }
  if (viewport.selection > 0) {
    const gradient = context.createRadialGradient(center.x, center.y, 0, center.x, center.y, viewport.selection);
    gradient.addColorStop(0, "rgba(19, 147, 154, .33)");
    gradient.addColorStop(1, "rgba(19, 147, 154, 0)");
    context.fillStyle = gradient;
    context.strokeStyle = "rgba(7, 106, 120, .50)";
    context.beginPath();
    context.arc(center.x, center.y, viewport.selection, 0, 2 * Math.PI);
    context.fill();
    context.stroke();
  }
}

export function positionNearbyLabels(stage: HTMLElement) {
  const mapBounds = stage.getBoundingClientRect();
  const occupied = Array.from(stage.querySelectorAll(
    ".market-map-marker-center .market-map-label, .market-map-marker-center .market-map-pin, .market-map-attribution",
  ), (element) => element.getBoundingClientRect());

  for (const marker of stage.querySelectorAll<HTMLElement>(".market-map-marker-nearby")) {
    const label = marker.querySelector<HTMLElement>(".market-map-label");
    if (!label) continue;
    const firstSide = marker.offsetLeft > stage.clientWidth / 2 ? "left" : "right";
    const secondSide = firstSide === "left" ? "right" : "left";
    label.hidden = false;
    const placement = [firstSide, secondSide, "above", "below"].find((direction) => {
      marker.dataset.align = direction;
      const bounds = label.getBoundingClientRect();
      if (bounds.left < mapBounds.left || bounds.right > mapBounds.right
        || bounds.top < mapBounds.top || bounds.bottom > mapBounds.bottom) return false;
      const overlaps = occupied.some((item) => bounds.left < item.right && bounds.right > item.left
        && bounds.top < item.bottom && bounds.bottom > item.top);
      if (!overlaps) occupied.push(bounds);
      return !overlaps;
    });
    label.hidden = !placement;
  }
}
