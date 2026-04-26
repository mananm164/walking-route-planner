import { useEffect, useMemo, useRef, useState } from "react";
import useDebouncedValue from "../hooks/useDebouncedValue";
import { geocodeSearch, geocodeReverse } from "../api/geocode";

/**
 * Props:
 *  - value: { lat, lng, label } | null
 *  - onChange: (obj|null) => void
 */
export default function StartPicker({ value, onChange }) {
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [suggestions, setSuggestions] = useState([]);
  const [error, setError] = useState(null);
  const debounced = useDebouncedValue(query, 250);
  const listRef = useRef(null);

  // Fetch suggestions when typing
  useEffect(() => {
    let abort = false;
    async function run() {
      if (!debounced?.trim()) {
        setSuggestions([]);
        return;
      }
      try {
        setLoading(true);
        setError(null);
        const data = await geocodeSearch(debounced);
        if (!abort) setSuggestions(data.results || []);
      } catch (e) {
        if (!abort) setError("Search failed");
      } finally {
        if (!abort) setLoading(false);
      }
    }
    run();
    return () => (abort = true);
  }, [debounced]);

  // Pick one suggestion
  function selectSuggestion(s) {
    onChange?.({ lat: s.lat, lng: s.lng, label: s.name });
    setQuery(s.name);
    setSuggestions([]);
  }

  async function useLiveLocation() {
    if (!navigator.geolocation) {
      setError("Geolocation not supported by your browser");
      return;
    }
    setError(null);
    setLoading(true);
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        try {
          const lat = pos.coords.latitude;
          const lng = pos.coords.longitude;
          // Optional: fetch a display label for UX
          let label = `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
          try {
            const rev = await geocodeReverse({ lat, lng });
            if (rev?.name) label = rev.name;
          } catch {
            /* ignore reverse failures */
          }
          onChange?.({ lat, lng, label });
          setQuery(label);
          setSuggestions([]);
        } finally {
          setLoading(false);
        }
      },
      (err) => {
        setLoading(false);
        setError(err?.message || "Could not get your location");
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 30000 }
    );
  }

  function clearStart() {
    onChange?.(null);
    setQuery("");
    setSuggestions([]);
  }

  return (
    <div className="start-picker">
      <div className="row">
        <label className="label">Start</label>
        <button type="button" className="btn subtle" onClick={useLiveLocation}>
          Use my location
        </button>
      </div>

      <input
        className="input"
        placeholder="Search a place or address…"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        autoComplete="off"
      />

      {loading && <div className="muted">Searching…</div>}
      {error && <div className="error">{error}</div>}

      {suggestions.length > 0 && (
        <ul className="suggestions" ref={listRef}>
          {suggestions.map((s, i) => (
            <li key={i}>
              <button type="button" onClick={() => selectSuggestion(s)}>
                <div className="title">{s.name}</div>
                <div className="muted">
                  {s.type || ""} {s.class ? `• ${s.class}` : ""}
                </div>
              </button>
            </li>
          ))}
        </ul>
      )}

      {value && (
        <div className="picked">
          <div className="muted small">Chosen:</div>
          <div className="picked-label">{value.label}</div>
          <button type="button" className="btn link danger" onClick={clearStart}>
            clear
          </button>
        </div>
      )}
    </div>
  );
}