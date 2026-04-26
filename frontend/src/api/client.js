// client.js
import axios from "axios";

const baseURL = (import.meta.env.VITE_API_URL || "/api").replace(/\/$/, "");

const api = axios.create({
  baseURL,
  headers: { "Content-Type": "application/json" },
});

export async function getRoutes(params) {
  const res = await api.get("/routes/", { params });
  return res.data;
}

export async function getPOIs(params) {
  // DRF POIViewSet list
  const res = await api.get("/pois/", { params });
  return res.data;
}

export async function suggestRoutes(params) {
  // Backend path is /api/routes/suggest
  const res = await api.get("/routes/suggest", { params });
  return res.data;
}


export async function poisNear(params) {
  const qs = new URLSearchParams(params).toString();
  const res = await fetch(`/pois/near?${qs}`, {
    credentials: "same-origin",
  });
  if (!res.ok) throw new Error(`GET /pois/near -> ${res.status}: ${await res.text()}`);
  return res.json();
}

export async function poisAlongRoute(body) {
  const res = await fetch(`/pois/along-route`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
    credentials: "same-origin",
  });
  if (!res.ok) throw new Error(`POST /pois/along-route -> ${res.status}: ${await res.text()}`);
  return res.json();
}

export function getCSRFCookie(name = "csrftoken") {
  const m = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return m ? decodeURIComponent(m[1]) : "";
}

export async function suggestMixedRoutes({
  lat,
  lon,
  timeMin = 60,
  pace = 80,
  includeTransit = true,
  modes = ['bus', 'tram', 'train'],
  k = 3
}) {
  const response = await fetch('/api/routes/multimodal-suggest/', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      lat,
      lon,
      time_min: timeMin,
      pace,
      max_walk_m: 600,
      include_transit: includeTransit,
      include_circular: false,
      modes: modes,
      k: k
    })
  });
  
  if (!response.ok) {
    throw new Error('Failed to fetch routes');
  }

  return response.json();
}

export default api;