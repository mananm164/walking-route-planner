// Generic API helpers + specific endpoints used by the app
const BASE = import.meta.env.VITE_API_BASE || "/api";

function qs(params = {}) {
  const pairs = Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== null && v !== "")
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`);
  return pairs.length ? `?${pairs.join("&")}` : "";
}

async function getJSON(path, params) {
  const url = `${BASE}${path}${qs(params)}`;
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  if (!res.ok) throw new Error(`GET ${url} -> ${res.status}`);
  return res.json();
}

// --- Existing exports can stay; below are new/used ones:

export async function fetchPois({ bbox, kind, limit = 100 } = {}) {
  return getJSON("/pois/", { bbox, kind, limit });
}

export async function suggestRoutes({
  lat,
  lon, // NOTE: backend expects 'lon' key name
  timeMin = 30,
  pace = 80,
  k = 3,
  nearPoiKind,
  nearPoiRadiusM,
} = {}) {
  const params = {
    lat,
    lon,
    time_min: timeMin,
    pace_m_per_min: pace,
    k,
  };
  if (nearPoiKind) params.near_poi_kind = nearPoiKind;
  if (nearPoiRadiusM) params.near_poi_radius_m = nearPoiRadiusM;
  return getJSON("/routes/suggest", params); // returns a GeoJSON FeatureCollection
}

// Re-export base in case other modules need it
export const API_BASE = BASE;

export default {
  fetchPois,
  suggestRoutes,
};