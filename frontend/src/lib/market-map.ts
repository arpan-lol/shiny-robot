import type { Bounds, GeoLocation } from "./geography";

export type Point = { x: number; y: number };
export type Size = { width: number; height: number };
export type Camera = Point & { scale: number };
type LonLat = [number, number];
export type Boundaries = LonLat[][][];
export type Basemap = { land: Boundaries; india: Bounds };

const WORLD: Bounds = [-180, -90, 180, 90];

export function mapPath(boundaries: Boundaries): Path2D {
  const path = new Path2D();
  for (const polygon of boundaries) {
    for (const ring of polygon) {
      for (const [index, [longitude, latitude]] of ring.entries()) {
        if (index === 0) path.moveTo(longitude, -latitude);
        else path.lineTo(longitude, -latitude);
      }
      path.closePath();
    }
  }
  return path;
}

function worldScale(size: Size): number {
  return Math.min(size.width / (WORLD[2] - WORLD[0]), size.height / (WORLD[3] - WORLD[1]));
}

function clamp(value: number, min: number, max: number): number {
  return min < max ? Math.max(min, Math.min(max, value)) : (min + max) / 2;
}

export function constrainCamera(camera: Camera, size: Size): Camera {
  const scale = Math.max(worldScale(size), camera.scale);
  const halfWidth = size.width / (2 * scale);
  const halfHeight = size.height / (2 * scale);
  return {
    x: clamp(camera.x, WORLD[0] + halfWidth, WORLD[2] - halfWidth),
    y: clamp(camera.y, -WORLD[3] + halfHeight, -WORLD[1] - halfHeight),
    scale,
  };
}

export function fitCamera(bounds: Bounds, size: Size, currentScale?: number): Camera {
  const [west, south, east, north] = bounds;
  // Use the current scale for a single point. Reserve space around multi-point and region extents.
  const scale = east === west && north === south
    ? currentScale ?? worldScale(size)
    : Math.min(size.width / (east - west), size.height / (north - south)) / Math.SQRT2;
  return constrainCamera({ x: (west + east) / 2, y: -(south + north) / 2, scale }, size);
}

export function selectionBounds(locations: GeoLocation[]): Bounds {
  return locations.reduce<Bounds>((result, location) => {
    const { latitude, longitude, bounds } = location;
    const [west, south, east, north] = bounds ?? [longitude, latitude, longitude, latitude];
    return [Math.min(result[0], west), Math.min(result[1], south), Math.max(result[2], east), Math.max(result[3], north)];
  }, [180, 90, -180, -90]);
}

export function moveCamera(camera: Camera, size: Size, from: Point, to: Point, factor = 1): Camera {
  const proposed = camera.scale * factor;
  const scale = Number.isFinite(proposed) ? Math.max(worldScale(size), proposed) : camera.scale;
  const center = { x: size.width / 2, y: size.height / 2 };
  return constrainCamera({
    x: camera.x + (from.x - center.x) / camera.scale - (to.x - center.x) / scale,
    y: camera.y + (from.y - center.y) / camera.scale - (to.y - center.y) / scale,
    scale,
  }, size);
}

export function drawMap(
  canvas: HTMLCanvasElement, size: Size, camera: Camera, land: Path2D | null,
  regions: Map<string, Map<string, Path2D>>, locations: GeoLocation[],
) {
  const pixelRatio = window.devicePixelRatio;
  const width = Math.round(size.width * pixelRatio);
  const height = Math.round(size.height * pixelRatio);
  if (canvas.width !== width) canvas.width = width;
  if (canvas.height !== height) canvas.height = height;
  const context = canvas.getContext("2d");
  if (!context) return;

  context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
  context.fillStyle = "#e6f1f1";
  context.fillRect(0, 0, size.width, size.height);
  const { x, y, scale } = camera;
  const offset = { x: size.width / 2 - x * scale, y: size.height / 2 - y * scale };
  context.save();
  context.translate(offset.x, offset.y);
  context.scale(scale, scale);
  if (land) {
    context.fillStyle = "#f7fbf9";
    context.strokeStyle = "#aac7c8";
    context.lineWidth = 1 / scale;
    context.fill(land);
    context.stroke(land);
  }
  for (const paths of regions.values()) {
    context.strokeStyle = "#b7cece";
    context.lineWidth = 1 / scale;
    for (const path of paths.values()) context.stroke(path);
  }
  for (const location of locations) {
    const path = regions.get(location.country)?.get(location.id);
    if (!path) continue;
    context.fillStyle = "#98c5c4";
    context.strokeStyle = "#07515c";
    context.lineWidth = 2 / scale;
    context.fill(path);
    context.stroke(path);
  }
  context.restore();

  for (const location of locations) {
    if (location.kind !== "city") continue;
    const x = offset.x + location.longitude * scale;
    const y = offset.y - location.latitude * scale;
    context.beginPath();
    context.arc(x, y, 6, 0, Math.PI * 2);
    context.strokeStyle = "#fff";
    context.lineWidth = 2;
    context.fillStyle = "#07515c";
    context.fill();
    context.stroke();
    context.font = "600 13px system-ui";
    context.lineWidth = 4;
    context.lineJoin = "round";
    context.strokeText(location.name, x + 10, y + 4);
    context.fillText(location.name, x + 10, y + 4);
  }
}
