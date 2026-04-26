// frontend/src/components/PoiLayer.jsx
import { useEffect, useMemo, useRef, useState } from "react";
import { LayerGroup, CircleMarker, Popup, useMapEvents } from "react-leaflet";
import { fetchPoisNear } from "../lib/poisAPI";

// quick Haversine (meters)
function haversineM([lat1, lon1], [lat2, lon2]) {
  const R = 6371000;
  const toRad = (d) => (d * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(a));
}

function computeViewportQuery(map, [minR, maxR]) {
  const center = map.getCenter(); // {lat, lng}
  const bounds = map.getBounds();
  const ne = bounds.getNorthEast();
  // radius ~ center -> NE corner
  let radiusM = Math.round(haversineM([center.lat, center.lng], [ne.lat, ne.lng]));
  radiusM = Math.max(minR, Math.min(maxR, radiusM));
  return { lat: center.lat, lon: center.lng, radiusM };
}

export default function PoiLayer({
  categories = ["pub", "cafe"],
  radiusClamp = [200, 1200],
  limit = 50,
  minZoom = 14,
  visible = true,
}) {
  const map = useMapEvents({
    moveend: () => scheduleFetch(),
    zoomend: () => scheduleFetch(),
  });

  const [features, setFeatures] = useState([]);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const tRef = useRef(null);

  const scheduleFetch = () => {
    if (!visible) return;
    if (tRef.current) clearTimeout(tRef.current);
    tRef.current = setTimeout(doFetch, 250); // debounce
  };

  const doFetch = async () => {
    if (!visible) return;
    if (map.getZoom() < minZoom) {
      setFeatures([]);
      return;
    }
    try {
      setLoading(true);
      setErr("");
      const q = computeViewportQuery(map, radiusClamp);
      const gj = await fetchPoisNear({
        ...q,
        cats: categories,
        limit,
      });
      setFeatures(gj.features || []);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    scheduleFetch();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible, categories.join(","), minZoom]);

  const markers = useMemo(
    () =>
      (features || []).map((f) => {
        const [lon, lat] = f.geometry.coordinates;
        const props = f.properties || {};
        const cat = (props.category || "").toLowerCase();
        const isPub = cat === "pub";
        const isCafe = cat === "cafe";
        const color = isPub ? "#cc4b37" : isCafe ? "#2a71d0" : "#666";

        return (
          <CircleMarker
            key={`poi-${props.id}-${lon},${lat}`}
            center={[lat, lon]}
            radius={7}
            pathOptions={{ color, weight: 2, fillOpacity: 0.9 }}
          >
            <Popup>
              <div style={{ minWidth: 220 }}>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>{props.name || "Unnamed"}</div>
                <div style={{ fontSize: 12, opacity: 0.8, marginBottom: 6 }}>
                  {cat.toUpperCase()} {props.address ? " • " + props.address : ""}
                </div>
                {props.rating != null && (
                  <div style={{ fontSize: 12, marginBottom: 6 }}>
                    Rating: {props.rating} ({props.rating_count ?? 0})
                  </div>
                )}
                <div style={{ display: "flex", gap: 8 }}>
                  <a
                    href={`https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(
                      props.name || ""
                    )}&query_place_id=`}
                    target="_blank"
                    rel="noreferrer"
                    style={{
                      fontSize: 12,
                      textDecoration: "none",
                      border: "1px solid #ddd",
                      padding: "4px 8px",
                      borderRadius: 6,
                    }}
                  >
                    Open in Maps
                  </a>
                </div>
              </div>
            </Popup>
          </CircleMarker>
        );
      }),
    [features]
  );

  if (!visible) return null;

  return (
    <LayerGroup>
      {markers}
      {loading && (
        <div
          className="leaflet-top leaflet-right"
          style={{ position: "absolute", zIndex: 500 }}
        >
          <div
            style={{
              margin: 12,
              background: "white",
              border: "1px solid #ddd",
              padding: "6px 10px",
              borderRadius: 8,
              fontSize: 12,
            }}
          >
            Loading POIs…
          </div>
        </div>
      )}
      {err && (
        <div className="leaflet-bottom leaflet-right" style={{ position: "absolute", zIndex: 500 }}>
          <div
            style={{
              margin: 12,
              background: "white",
              border: "1px solid #f2caca",
              padding: "6px 10px",
              borderRadius: 8,
              fontSize: 12,
              color: "#c00",
            }}
          >
            {err}
          </div>
        </div>
      )}
    </LayerGroup>
  );
}