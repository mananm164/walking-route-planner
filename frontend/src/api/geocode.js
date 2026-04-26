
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

export async function geocodeSearch(query) {
  return getJSON("/geocode/search", { query });
}

export async function geocodeReverse({ lat, lng }) {
  return getJSON("/geocode/reverse", { lat, lng });
}