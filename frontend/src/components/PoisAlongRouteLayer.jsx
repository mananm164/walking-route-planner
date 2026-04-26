// frontend/src/components/PoisAlongRouteLayer.jsx
import { useEffect, useMemo, useState } from "react";
import { LayerGroup, CircleMarker, Popup } from "react-leaflet";
import { fetchPoisAlongRoute } from "../lib/poisAPI";

export default function PoisAlongRouteLayer({
  lineGeoJSON, // { type:"LineString", coordinates:[[lon,lat], ...] }
  bufferM = 150,
  categories = ["pub", "cafe"],
  maxPerKm = 30,
  visible = true,
}) {
  const [features, setFeatures] = useState([]);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let ignore = false;
    const go = async () => {
      if (!visible || !lineGeoJSON || !Array.isArray(lineGeoJSON.coordinates)) {
        setFeatures([]);
        return;
      }
      try {
        setLoading(true);
        setErr("");
        const gj = await fetchPoisAlongRoute({
          line: lineGeoJSON,
          bufferM,
          cats: categories,
          maxPerKm,
        });
        if (!ignore) setFeatures(gj.features || []);
      } catch (e) {
        if (!ignore) setErr(String(e.message || e));
      } finally {
        if (!ignore) setLoading(false);
      }
    };
    go();
    return () => {
      ignore = true;
    };
  }, [JSON.stringify(lineGeoJSON), bufferM, categories.join(","), maxPerKm, visible]);

  const markers = useMemo(
    () =>
      (features || []).map((f) => {
        const [lon, lat] = f.geometry.coordinates;
        const p = f.properties || {};
        const cat = (p.category || "").toLowerCase();
        const color = cat === "pub" ? "#cc4b37" : cat === "cafe" ? "#2a71d0" : "#666";
        return (
          <CircleMarker
            key={`along-${p.id}-${lon},${lat}`}
            center={[lat, lon]}
            radius={7}
            pathOptions={{ color, weight: 2, fillOpacity: 0.9 }}
          >
            <Popup>
              <div style={{ minWidth: 220 }}>
                <div style={{ fontWeight: 600, marginBottom: 4 }}>{p.name || "Unnamed"}</div>
                <div style={{ fontSize: 12, opacity: 0.8, marginBottom: 6 }}>
                  {cat.toUpperCase()} {p.address ? " • " + p.address : ""}
                </div>
                {typeof p.distance_to_route_m === "number" && (
                  <div style={{ fontSize: 12, marginBottom: 6 }}>
                    ~{Math.round(p.distance_to_route_m)}m off route
                  </div>
                )}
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
        <div className="leaflet-top leaflet-right" style={{ position: "absolute", zIndex: 500 }}>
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
            Loading POIs along route…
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