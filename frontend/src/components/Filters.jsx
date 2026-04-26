// Filters.jsx
import React, { useEffect, useRef, useState } from "react";
import TransitControls from "./TransitControls";

const DEFAULTS = {
  cats: ["pub", "cafe"],
  showNear: true,
  showAlong: true,
  radiusM: 800,
  bufferM: 150,
  limit: 20,
  start: null, // { lat, lng, label }
  transitEnabled: false,
  showBus: true,
  showTram: true,
  showTrain: true,
};

export default function Filters({ value, onChange }) {
  const [local, setLocal] = useState({ ...DEFAULTS, ...(value || {}) });

  // Geocode (search) state
  const [q, setQ] = useState(""); // search query shown in the input
  const [suggestions, setSuggestions] = useState([]);
  const [loadingSug, setLoadingSug] = useState(false);
  const [geoErr, setGeoErr] = useState(null);
  const abortRef = useRef(null);

  // Bubble changes to parent
  useEffect(() => {
    onChange && onChange(local);
  }, [local]);

  // Debounced geocode lookup to backend /geocode/search
  useEffect(() => {
    const trimmed = q.trim();
    if (trimmed.length < 3) {
      setSuggestions([]);
      if (abortRef.current) abortRef.current.abort();
      return;
    }

    const ctrl = new AbortController();
    abortRef.current = ctrl;
    const t = setTimeout(async () => {
      setLoadingSug(true);
      try {
        const res = await fetch(
          `/geocode/search?query=${encodeURIComponent(trimmed)}`,
          { signal: ctrl.signal }
        );
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        setSuggestions(data.results || []);
      } catch (e) {
        if (e.name !== "AbortError") setSuggestions([]);
      } finally {
        setLoadingSug(false);
      }
    }, 250);

    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [q]);

  const toggleCat = (cat) =>
    setLocal((s) => ({
      ...s,
      cats: s.cats.includes(cat) ? s.cats.filter((c) => c !== cat) : [...s.cats, cat],
    }));

  const pickSuggestion = (s) => {
    setLocal((prev) => ({
      ...prev,
      start: { lat: s.lat, lng: s.lng, label: s.name },
    }));
    setQ(s.name);
    setSuggestions([]);
  };

  const clearStart = () => {
    setLocal((prev) => ({ ...prev, start: null }));
    setQ("");
    setSuggestions([]);
  };

  const useMyLocation = () => {
    setGeoErr(null);
    if (!("geolocation" in navigator)) {
      setGeoErr("Geolocation not supported by this browser.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const lat = pos.coords.latitude;
        const lng = pos.coords.longitude;
        // Try reverse geocode to get a friendly label
        let label = "My location";
        try {
          const r = await fetch(`/geocode/reverse?lat=${lat}&lng=${lng}`);
          if (r.ok) {
            const j = await r.json();
            label = j.name || label;
          }
        } catch {
          /* ignore */
        }
        setLocal((prev) => ({ ...prev, start: { lat, lng, label } }));
        setQ(label);
        setSuggestions([]);
      },
      (err) => setGeoErr(err?.message || "Could not get current location"),
      { enableHighAccuracy: true, maximumAge: 60000, timeout: 10000 }
    );
  };

  return (
    <div style={{ display: "grid", gap: 12, fontSize: 13, position: "relative" }}>
      {/* --- Start point picker --- */}
      <div style={{ display: "grid", gap: 6 }}>
        <div style={{ fontWeight: 600 }}>Start point</div>

        <div style={{ display: "flex", gap: 6 }}>
          <input
            type="text"
            placeholder="Search a place, street, park…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            style={{ flex: 1, padding: "6px 8px" }}
          />
          <button type="button" onClick={useMyLocation} style={{ padding: "6px 8px" }}>
            Use my location
          </button>
        </div>

        {/* Selected start summary */}
        {local.start ? (
          <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
            <div style={{ lineHeight: 1.3 }}>
              <div style={{ fontWeight: 500 }}>{local.start.label}</div>
              <div style={{ opacity: 0.7 }}>
                {local.start.lat.toFixed(5)}, {local.start.lng.toFixed(5)}
              </div>
            </div>
            <button type="button" onClick={clearStart}>
              Clear
            </button>
          </div>
        ) : (
          <div style={{ opacity: 0.7 }}>No start selected</div>
        )}

        {/* Autocomplete dropdown */}
        {q.trim().length >= 3 && suggestions.length > 0 && (
          <div
            style={{
              position: "absolute",
              top: 78, 
              left: 0,
              right: 0,
              background: "white",
              border: "1px solid #e5e7eb",
              borderRadius: 6,
              boxShadow: "0 6px 18px rgba(0,0,0,0.08)",
              zIndex: 1000,
              maxHeight: 260,
              overflowY: "auto",
            }}
          >
            {suggestions.map((s, i) => (
              <div
                key={`${s.lat}-${s.lng}-${i}`}
                onClick={() => pickSuggestion(s)}
                style={{
                  padding: "8px 10px",
                  cursor: "pointer",
                  borderBottom: "1px solid #f3f4f6",
                }}
                onMouseDown={(e) => e.preventDefault()} // avoid input blur issues
              >
                <div style={{ fontWeight: 500 }}>{s.name}</div>
                <div style={{ fontSize: 12, opacity: 0.75 }}>
                  {s.class || ""} {s.type ? `• ${s.type}` : ""}
                </div>
              </div>
            ))}
          </div>
        )}
        {loadingSug && <div style={{ opacity: 0.7 }}>Searching…</div>}
        {geoErr && <div style={{ color: "#b91c1c" }}>{geoErr}</div>}
      </div>

      {/* --- POI controls (existing) --- */}
      <div style={{ display: "grid", gap: 8 }}>
        <div style={{ fontWeight: 600 }}>POI categories</div>
        {["pub", "cafe", "park"].map((c) => (
          <label key={c} style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <input
              type="checkbox"
              checked={local.cats.includes(c)}
              onChange={() => toggleCat(c)}
            />
            {c}
          </label>
        ))}
      </div>

      <label style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 6 }}>
        <input
          type="checkbox"
          checked={local.showNear}
          onChange={(e) => setLocal((s) => ({ ...s, showNear: e.target.checked }))}
        />
        Show POIs near map
      </label>

      <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <input
          type="checkbox"
          checked={local.showAlong}
          onChange={(e) => setLocal((s) => ({ ...s, showAlong: e.target.checked }))}
        />
        Show POIs along selected route
      </label>

      <label style={{ display: "flex", alignItems: "center", gap: 8, marginTop: 6 }}>
        Radius (near map, m)
        <input
          type="number"
          min={50}
          max={3000}
          step={50}
          value={local.radiusM}
          onChange={(e) =>
            setLocal((s) => ({ ...s, radiusM: Number(e.target.value || 0) }))
          }
          style={{ width: 90 }}
        />
      </label>

      <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
        Buffer (along route, m)
        <input
          type="number"
          min={50}
          max={500}
          step={10}
          value={local.bufferM}
          onChange={(e) =>
            setLocal((s) => ({ ...s, bufferM: Number(e.target.value || 0) }))
          }
          style={{ width: 90 }}
        />
      </label>

      <label style={{ display: "flex", alignItems: "center", gap: 8 }}>
        Limit (near map)
        <input
          type="number"
          min={5}
          max={100}
          step={5}
          value={local.limit}
          onChange={(e) =>
            setLocal((s) => ({ ...s, limit: Number(e.target.value || 0) }))
          }
          style={{ width: 90 }}
        />
      </label>
      
      {/* Transit Controls */}
      <TransitControls
        transitEnabled={local.transitEnabled || false}
        onToggleTransit={(enabled) => setLocal((s) => ({ ...s, transitEnabled: enabled }))}
        filters={{
          showBus: local.showBus ?? true,
          showTram: local.showTram ?? true,
          showTrain: local.showTrain ?? true,
        }}
        onFilterChange={(key, val) => setLocal((s) => ({ ...s, [key]: val }))}
      />

    </div>
  );
}