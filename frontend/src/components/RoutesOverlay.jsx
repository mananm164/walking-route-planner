import { GeoJSON, LayerGroup, Marker, Popup, useMap } from "react-leaflet";
import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { suggestRoutes as apiSuggestRoutes } from "../lib/api";

// convert various route shapes → GeoJSON LineString coords [lon,lat]
function toGeoJsonLineCoords(route) {
  if (!route) return null;

  // 1) GeoJSON Feature with LineString geometry
  if (route.type === "Feature" && route.geometry?.type === "LineString") {
    return route.geometry.coordinates;
  }

  // 2) Raw GeoJSON geometry
  if (route.geometry?.type === "LineString") {
    return route.geometry.coordinates;
  }

  // 3) Plain array of [lat,lng] or [lng,lat]
  if (Array.isArray(route) && Array.isArray(route[0])) {
    const [a, b] = route[0];
    if (Math.abs(a) <= 90 && Math.abs(b) <= 180) {
      // looks like [lat,lng]
      return route.map(([lat, lng]) => [lng, lat]);
    }
    return route; // assume [lng,lat]
  }

  // 4) Array of {lat, lng}
  if (Array.isArray(route) && route[0] && typeof route[0] === "object") {
    if ("lat" in route[0] && "lng" in route[0]) {
      return route.map(({ lat, lng }) => [lng, lat]);
    }
  }

  // 5) Nested shapes
  const maybe = route.path || route.latlngs || route.coords;
  if (maybe) return toGeoJsonLineCoords(maybe);

  return null;
}

async function fetchPoisAlongRoute({
  coordinates,
  bufferM = 150,
  cats = ["pub", "cafe"],
  maxPerKm = 30,
}) {
  const body = {
    line: { type: "LineString", coordinates },
    buffer_m: bufferM,
    cats,
    max_per_km: maxPerKm,
  };
  const res = await fetch("/pois/along-route", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`along-route failed: ${res.status}`);
  return res.json(); // GeoJSON
}

// Layer that watches the currently "active" route and fetches POIs around it
export function AlongRoutePoisLayer({
  routes, // array of features or shapes
  activeRouteIndex = 0,
  activeRoute = null,
  bufferM = 150,
  cats = ["pub", "cafe"],
  enabled = true,
}) {
  const [features, setFeatures] = useState([]);
  const inflight = useRef(0);

  const lineCoords = useMemo(() => {
    if (activeRoute) return toGeoJsonLineCoords(activeRoute);
    if (routes && routes.length) {
      const r = routes[activeRouteIndex] || routes[0];
      return toGeoJsonLineCoords(r);
    }
    return null;
  }, [activeRoute, routes, activeRouteIndex]);

  useEffect(() => {
    let cancelled = false;
    async function go() {
      if (!enabled || !lineCoords || lineCoords.length < 2) {
        setFeatures([]);
        return;
      }
      try {
        inflight.current++;
        const gj = await fetchPoisAlongRoute({
          coordinates: lineCoords,
          bufferM,
          cats,
          maxPerKm: 50,
        });
        if (!cancelled && --inflight.current === 0) {
          setFeatures(gj.features || []);
        }
      } catch {
        /* optional: toast/log */
      }
    }
    go();
    return () => {
      cancelled = true;
    };
    // stringify arrays to create stable deps without re-renders on same content
  }, [enabled, bufferM, JSON.stringify(cats), JSON.stringify(lineCoords)]);

  if (!enabled || !features.length) return null;

  return (
    <LayerGroup>
      {features.map((f) => {
        const [lon, lat] = f.geometry.coordinates;
        const p = f.properties || {};
        return (
          <Marker key={`poi-route-${p.id || `${lat}-${lon}`}`} position={[lat, lon]}>
            <Popup>
              <div style={{ minWidth: 220 }}>
                <div style={{ fontWeight: 600 }}>{p.name || "Unnamed"}</div>
                <div style={{ fontSize: 12, opacity: 0.85 }}>{p.category}</div>
                {p.address && <div style={{ marginTop: 6 }}>{p.address}</div>}
                {(p.distance_to_route_m != null || p.m_fraction != null) && (
                  <div style={{ marginTop: 8, fontSize: 12 }}>
                    {p.distance_to_route_m != null && (
                      <>~{Math.round(p.distance_to_route_m)} m off route</>
                    )}
                    {p.m_fraction != null && (
                      <div style={{ opacity: 0.8 }}>
                        route position: {(p.m_fraction * 100).toFixed(0)}%
                      </div>
                    )}
                  </div>
                )}
              </div>
            </Popup>
          </Marker>
        );
      })}
    </LayerGroup>
  );
}


export default function RoutesOverlay({
  routes, 
  start = null,
  timeMin = 30,
  pace = 80,
  k = 3,
  nearPoiKind,
  nearPoiRadiusM,
  activeRouteIndex = 0,
  enableAlongPOIs = true,
  allowFetch = true,
  onRoutesUpdate,
}) {
  const map = useMap();
  const [localRoutes, setLocalRoutes] = useState(null); // FeatureCollection
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState(null);

  // Prefer routes from parent; otherwise use what we fetched
  const routesFc = routes || localRoutes;

  // Fit bounds when new routes arrive
  useEffect(() => {
    if (!routesFc?.features?.length || !map) return;
    const first = routesFc.features[0];
    if (!first?.geometry?.coordinates?.length) return;
    const latlngs = first.geometry.coordinates.map(([lng, lat]) => [lat, lng]);
    const bounds = latlngs.reduce(
      (b, ll) => b.extend(ll),
      L.latLngBounds(latlngs[0], latlngs[0])
    );
    map.fitBounds(bounds, { padding: [24, 24] });
  }, [routesFc, map]);

  async function handleSuggest() {
    if (!start) {
      alert("Pick a start location (search or use my location) first.");
      return;
    }
    setErr(null);
    setLoading(true);
    try {
      const fc = await apiSuggestRoutes({
        lat: start.lat,
        lon: start.lng, // backend expects 'lon'
        timeMin,
        pace,
        k,
        nearPoiKind,
        nearPoiRadiusM,
      });
      setLocalRoutes(fc);
      onRoutesUpdate?.(fc);
    } catch (e) {
      setErr(e.message || "Failed to fetch routes");
    } finally {
      setLoading(false);
    }
  }

  return (
    <>
      {/* Optional start marker */}
      {start && (
        <Marker position={[start.lat, start.lng]}>
          <Popup>Start: {start.label || `${start.lat.toFixed(5)}, ${start.lng.toFixed(5)}`}</Popup>
        </Marker>
      )}

      {/* Draw routes if present */}
      {routesFc?.features?.length ? (
        <>
          <GeoJSON
            data={routesFc}
            style={() => ({ weight: 4 })}
            onEachFeature={(feature, layer) => {
              const p = feature.properties || {};
              const km = ((p.length_m || 0) / 1000).toFixed(2);
              layer.bindPopup(`Length: ${km} km • Score: ${p.score ?? "–"}`);
            }}
          />
          <AlongRoutePoisLayer
            routes={routesFc.features}
            activeRouteIndex={activeRouteIndex}
            bufferM={150}
            cats={["pub", "cafe"]}
            enabled={enableAlongPOIs}
          />
        </>
      ) : null}

      {/* Simple control overlay for suggesting routes*/}
      {allowFetch && (
        <div
          className="map-ui top-left"
          style={{
            position: "absolute",
            top: 12,
            left: 12,
            zIndex: 500,
            display: "flex",
            flexDirection: "column",
            gap: 6,
          }}
        >
          <button
            className="btn primary"
            onClick={handleSuggest}
            disabled={loading || !start}
            title={!start ? "Pick a start first" : "Find walking routes"}
            style={{ padding: "8px 10px", borderRadius: 6 }}
          >
            {loading ? "Finding…" : "Suggest routes"}
          </button>
          {err && <div style={{ color: "#b91c1c" }}>{err}</div>}
          {routesFc?.features?.length ? (
            <div style={{ color: "#6b7280" }}>
              Found {routesFc.features.length} route
              {routesFc.features.length > 1 ? "s" : ""}
            </div>
          ) : null}
        </div>
      )}
    </>
  );
}