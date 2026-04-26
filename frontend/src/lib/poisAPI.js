// frontend/src/lib/poisApi.js
const BASE =
  (typeof import.meta !== "undefined" && import.meta.env && import.meta.env.VITE_BACKEND_URL) ||
  ""; // same-origin in dev via compose port mapping

async function asJson(res) {
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`POI API ${res.status}: ${text.slice(0, 300)}`);
  }
  return res.json();
}

export async function fetchPoisNear({ lat, lon, radiusM = 800, cats = ["pub", "cafe"], limit = 30 }) {
  const q = new URLSearchParams({
    lat: String(lat),
    lon: String(lon),
    radius_m: String(radiusM),
    cats: cats.join(","),
    limit: String(limit),
  });
  const res = await fetch(`${BASE}/pois/near?${q.toString()}`, { credentials: "omit" });
  return asJson(res);
}

export async function fetchPoisAlongRoute({
  line, // GeoJSON LineString with coords [[lon,lat], ...]
  bufferM = 150,
  cats = ["pub", "cafe"],
  maxPerKm = 30,
}) {
  const res = await fetch(`${BASE}/pois/along-route`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "omit",
    body: JSON.stringify({
      line,
      buffer_m: bufferM,
      cats,
      max_per_km: maxPerKm,
    }),
  });
  return asJson(res);
}