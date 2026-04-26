import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  MapContainer,
  TileLayer,
  Polyline,
  useMap,
  LayerGroup,
  Marker,
  Popup,
  useMapEvents,
} from "react-leaflet";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { Link } from "react-router-dom";
import {
  MapPin,
  Compass,
  Navigation,
  RotateCcw,
  Bus,
  Clock,
  Minus,
  History,
  Map,
  Sparkles,
  CheckCircle2,
  AlertCircle,
  LogOut,
  User,
  LogIn,
  UserPlus,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { geocodeSearch, geocodeReverse } from "../api/geocode";
import useDebouncedValue from "../hooks/useDebouncedValue";
import RouteHistoryPanel from "./HistoryPanel.jsx";
import RoutesBottomSheet from "./RoutesBottomSheet";
import "../styles/MapView.css";
import TransitLayer from "./TransitLayer";
import NextDeparturesPanel from "./NextDeparturesPanel";
import TransitControls from "./TransitControls";
import POIDetailsPanel from "./POIDetailsPanel";
import DiscoverySearchBar from "./DiscoverySearchBar";
import { discoverRoutes } from "../api/discoveryAPI";
import { createRouteHistory } from "../api/routeHistoryAPI.js";

/* Custom POI markers */
const POI_CATEGORY_STYLES = {
  pub:        { bg: '#fef9c3', border: '#ca8a04', emoji: '🍺' },
  bar:        { bg: '#fef9c3', border: '#ca8a04', emoji: '🍸' },
  cafe:       { bg: '#fce7f3', border: '#db2777', emoji: '☕' },
  restaurant: { bg: '#fff7ed', border: '#ea580c', emoji: '🍽️' },
  park:       { bg: '#dcfce7', border: '#16a34a', emoji: '🌳' },
  museum:     { bg: '#f3e8ff', border: '#9333ea', emoji: '🏛️' },
  shop:       { bg: '#dbeafe', border: '#2563eb', emoji: '🛍️' },
  library:    { bg: '#fef3c7', border: '#b45309', emoji: '📚' },
  hotel:      { bg: '#e0f2fe', border: '#0284c7', emoji: '🏨' },
  cinema:     { bg: '#fce7f3', border: '#be185d', emoji: '🎬' },
};
const POI_DEFAULT_STYLE = { bg: '#ccfbf1', border: '#0d9488', emoji: '📍' };

function createPOIIcon(category) {
  const s = POI_CATEGORY_STYLES[category?.toLowerCase()] || POI_DEFAULT_STYLE;
  const html = `<div style="
    width:28px;height:28px;
    background:${s.bg};
    border:2px solid ${s.border};
    border-radius:50%;
    display:flex;align-items:center;justify-content:center;
    font-size:13px;line-height:1;
    box-shadow:0 1px 4px rgba(0,0,0,0.18),0 0 0 1.5px rgba(255,255,255,0.7);
    cursor:pointer;
  ">${s.emoji}</div>`;
  return L.divIcon({
    html,
    className: '',
    iconSize:   [28, 28],
    iconAnchor: [14, 14],
    popupAnchor:[0, -18],
  });
}

/* Custom start-location marker */
function createStartIcon() {
  const svg = `
    <svg xmlns="http://www.w3.org/2000/svg" width="36" height="44" viewBox="0 0 36 44">
      <circle cx="18" cy="18" r="16" fill="rgba(13,148,136,0.15)"/>
      <circle cx="18" cy="18" r="11" fill="#0d9488"/>
      <circle cx="18" cy="18" r="5" fill="white"/>
      <line x1="18" y1="28" x2="18" y2="43" stroke="#0d9488" stroke-width="2.5" stroke-linecap="round"/>
    </svg>`;
  return L.divIcon({
    html: svg,
    className: "",
    iconSize: [36, 44],
    iconAnchor: [18, 43],
    popupAnchor: [0, -44],
  });
}

/* Map helpers */
function MapFitter({ routes }) {
  const map = useMap();
  useEffect(() => {
    if (!map || !routes?.features?.length) return;
    const group = L.featureGroup(
      routes.features.map((f) =>
        L.polyline(f.geometry.coordinates.map(([lng, lat]) => [lat, lng]), { weight: 0 })
      )
    );
    const bounds = group.getBounds();
    if (bounds.isValid()) map.fitBounds(bounds.pad(0.1), { animate: true });
  }, [map, routes]);
  return null;
}

function MultiModalFitter({ route }) {
  const map = useMap();
  useEffect(() => {
    if (!map || !route?.legs) return;
    const points = [];
    route.legs.forEach((leg) => {
      if (leg.coordinates) leg.coordinates.forEach(([lon, lat]) => points.push([lat, lon]));
      if (leg.from) points.push([leg.from.lat, leg.from.lon]);
      if (leg.to) points.push([leg.to.lat, leg.to.lon]);
    });
    if (points.length > 0) {
      const bounds = L.latLngBounds(points);
      if (bounds.isValid()) map.fitBounds(bounds.pad(0.15), { animate: true });
    }
  }, [map, route]);
  return null;
}

function MapFitterPoints({ points }) {
  const map = useMap();
  useEffect(() => {
    if (!map || points.length === 0) return;
    const bounds = L.latLngBounds(points);
    if (bounds.isValid()) map.fitBounds(bounds.pad(0.15), { animate: true });
  }, [map, points]);
  return null;
}

function MapBinder({ onReady }) {
  const map = useMap();
  useEffect(() => { if (map) onReady(map); }, [map, onReady]);
  return null;
}

/* Centered Search Bar  */
function CenteredSearchBar({ onStartChange }) {
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [isExpanded, setIsExpanded] = useState(false);
  const debounced = useDebouncedValue(query, 300);
  const searchRef = useRef(null);

  useEffect(() => {
    let abort = false;
    async function run() {
      if (!debounced?.trim()) { setSuggestions([]); return; }
      try {
        setLoading(true); setError(null);
        const data = await geocodeSearch(debounced);
        if (!abort) setSuggestions(data.results || []);
      } catch {
        if (!abort) setError("Search failed");
      } finally {
        if (!abort) setLoading(false);
      }
    }
    run();
    return () => { abort = true; };
  }, [debounced]);

  useEffect(() => {
    function handleClick(e) {
      if (searchRef.current && !searchRef.current.contains(e.target)) {
        setSuggestions([]); setIsExpanded(false);
      }
    }
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, []);

  function selectSuggestion(s) {
    onStartChange({ lat: s.lat, lng: s.lng, label: s.name });
    setQuery(s.name); setSuggestions([]); setIsExpanded(false);
  }

  async function useLiveLocation() {
    if (!navigator.geolocation) { setError("Geolocation not supported"); return; }
    setError(null); setLoading(true);
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        try {
          const lat = pos.coords.latitude;
          const lng = pos.coords.longitude;
          let label = `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
          try {
            const rev = await geocodeReverse({ lat, lng });
            if (rev?.name) label = rev.name;
          } catch {}
          onStartChange({ lat, lng, label });
          setQuery(label); setSuggestions([]); setIsExpanded(false);
        } finally { setLoading(false); }
      },
      (err) => { setLoading(false); setError(err?.message || "Location unavailable"); }
    );
  }

  return (
    <div ref={searchRef} className="search-bar-container">
      <div className="search-bar">
        <button
          onClick={useLiveLocation}
          disabled={loading}
          className="location-btn"
          title="Use my location"
        >
          {loading
            ? <div className="search-spinner" />
            : <Navigation size={16} />}
        </button>
        <input
          type="text"
          placeholder="Search for a place to start…"
          value={query}
          onChange={(e) => { setQuery(e.target.value); setIsExpanded(true); }}
          onFocus={() => setIsExpanded(true)}
          className="search-input"
        />
        {query && (
          <button
            onClick={() => { setQuery(""); setSuggestions([]); onStartChange(null); }}
            className="clear-btn"
          >
            Clear
          </button>
        )}
      </div>

      {isExpanded && suggestions.length > 0 && (
        <div className="suggestions-dropdown">
          {suggestions.map((s, i) => (
            <button key={i} onClick={() => selectSuggestion(s)} className="suggestion-item">
              <span className="suggestion-pin"><MapPin size={13} /></span>
              <span className="suggestion-info">
                <div className="suggestion-name">{s.name}</div>
                <div className="suggestion-meta">{s.type || ""}{s.class ? ` · ${s.class}` : ""}</div>
              </span>
            </button>
          ))}
        </div>
      )}

      {loading && <div className="search-status">Searching…</div>}
      {error && <div className="search-error">{error}</div>}
    </div>
  );
}

/* User Footer (bottom of sidebar) */
function UserFooter() {
  const { isAuthenticated, user, logout } = useAuth();

  if (isAuthenticated) {
    const initials = (user?.username || "?")
      .split(" ")
      .map((w) => w[0])
      .join("")
      .toUpperCase()
      .slice(0, 2);

    return (
      <div className="user-footer">
        <div className="user-footer-avatar">{initials}</div>
        <div className="user-footer-info">
          <div className="user-footer-name">{user?.username}</div>
          <div className="user-footer-label">Signed in</div>
        </div>
        <button className="user-footer-logout" onClick={logout} title="Sign out">
          <LogOut size={15} />
        </button>
      </div>
    );
  }

  return (
    <div className="user-footer user-footer-anon">
      <div className="user-footer-anon-icon">
        <User size={18} />
      </div>
      <div className="user-footer-info">
        <div className="user-footer-name" style={{ color: "var(--color-text-muted)", fontWeight: 500 }}>
          Not signed in
        </div>
      </div>
      <div className="user-footer-auth-links">
        <Link to="/login" className="user-footer-link">
          <LogIn size={13} /> Login
        </Link>
        <Link to="/register" className="user-footer-link user-footer-link-primary">
          <UserPlus size={13} /> Register
        </Link>
      </div>
    </div>
  );
}

/* Sidebar  */
function Sidebar({
  startLocation,
  timeMin, setTimeMin,
  loop, setLoop,
  nearKind, setNearKind,
  onSuggest, loading, routes, error,
  transitEnabled, onToggleTransit,
  transitFilters, onTransitFilterChange,
  onShowHistory,
  includeTransit, onIncludeTransitChange,
  discoveryMode, onToggleDiscovery,
  onDiscoverySearch, discoveryLoading, discoveryError, discoveryMeta,
}) {
  const hasStart = !!startLocation;
  const sliderPct = Math.round(((timeMin - 10) / (240 - 10)) * 100);

  const poiOptions = [
    { value: "none", label: "None",  iconCls: "poi-icon-none", icon: <Minus size={13} color="var(--color-text-muted)" /> },
    { value: "pub",  label: "Pub",   iconCls: "poi-icon-pub",  icon: "🍺" },
    { value: "cafe", label: "Cafe",  iconCls: "poi-icon-cafe", icon: "☕" },
    { value: "park", label: "Park",  iconCls: "poi-icon-park", icon: "🌳" },
  ];

  return (
    <div className="sidebar">
      {/* Header */}
      <div className="sidebar-header">
        <div className="sidebar-brand">
          <div className="sidebar-brand-icon">
            <Compass size={18} />
          </div>
          <h1 className="sidebar-title">Take me for a Walk</h1>
        </div>
        <p className="sidebar-subtitle">Discover your perfect walk</p>
      </div>

      {/* Mode tabs */}
      {hasStart && (
        <div className="mode-tabs">
          <div className="mode-tabs-inner">
            <button
              className={`mode-tab ${!discoveryMode ? "active" : ""}`}
              onClick={() => discoveryMode && onToggleDiscovery()}
            >
              <Map size={14} /> Standard
            </button>
            <button
              className={`mode-tab ${discoveryMode ? "active" : ""}`}
              onClick={() => !discoveryMode && onToggleDiscovery()}
            >
              <Sparkles size={14} /> Discover
            </button>
          </div>
        </div>
      )}

      {/* Start location card */}
      {hasStart && (
        <div className="start-location-card">
          <span className="start-location-icon"><MapPin size={15} /></span>
          <div className="start-location-info">
            <div className="start-location-label">Starting from</div>
            <div className="start-location-text">{startLocation.label}</div>
          </div>
        </div>
      )}

      {/*  Standard mode  */}
      {hasStart && !discoveryMode && (
        <div className="sidebar-content">
          <div className="section-title">Walk Preferences</div>

          <div className="control-group">
            <label className="control-label"><Clock size={13} /> Duration</label>
            <div className="slider-control">
              <div className="slider-track">
                <input
                  type="range" min={10} max={240} step={5}
                  value={timeMin}
                  onChange={(e) => setTimeMin(Number(e.target.value))}
                  className="slider"
                  style={{ "--slider-pct": `${sliderPct}%` }}
                />
              </div>
              <span className="slider-value">{timeMin}m</span>
            </div>
          </div>

          <div className="control-group">
            <div
              className={`checkbox-card ${loop ? "checked" : ""}`}
              onClick={() => setLoop((v) => !v)}
              role="checkbox"
              aria-checked={loop}
              tabIndex={0}
              onKeyDown={(e) => e.key === " " && setLoop((v) => !v)}
            >
              <span className="checkbox-icon"><RotateCcw size={16} /></span>
              <div className="checkbox-content">
                <div className="checkbox-title">Circular route</div>
                <div className="checkbox-subtitle">Return to starting point</div>
              </div>
              <div className="toggle-switch" />
            </div>
          </div>

          <div className="control-group">
            <label className="control-label"><MapPin size={13} /> End destination</label>
            <div className="poi-grid">
              {poiOptions.map((opt) => (
                <button
                  key={opt.value}
                  onClick={() => setNearKind(opt.value)}
                  className={`poi-btn ${nearKind === opt.value ? "active" : ""}`}
                >
                  <span className={`poi-icon ${opt.iconCls}`}>{opt.icon}</span>
                  <span className="poi-label">{opt.label}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="control-group">
            <div
              className={`checkbox-card ${includeTransit ? "checked" : ""}`}
              onClick={() => onIncludeTransitChange(!includeTransit)}
              role="checkbox"
              aria-checked={includeTransit}
              tabIndex={0}
              onKeyDown={(e) => e.key === " " && onIncludeTransitChange(!includeTransit)}
            >
              <span className="checkbox-icon"><Bus size={16} /></span>
              <div className="checkbox-content">
                <div className="checkbox-title">Include Transit</div>
                <div className="checkbox-subtitle">Mix walking with bus/tram options</div>
              </div>
              <div className="toggle-switch" />
            </div>
          </div>

          <button
            onClick={onSuggest}
            disabled={loading}
            className={`suggest-btn ${loading ? "loading" : ""}`}
          >
            {loading
              ? <><div className="btn-spinner" /> Finding routes…</>
              : <><Compass size={16} /> Find Routes</>}
          </button>

          <button onClick={onShowHistory} className="history-btn-sidebar">
            <History size={15} /> Route History
          </button>

          {error && (
            <div className="error-box"><AlertCircle size={14} />{error}</div>
          )}

          {routes?.routes?.length > 0 && (
            <div className="success-box">
              <CheckCircle2 size={14} />
              Found {routes.routes.length} route{routes.routes.length !== 1 ? "s" : ""}
            </div>
          )}

          <div className="transit-section">
            <TransitControls
              transitEnabled={transitEnabled}
              onToggleTransit={onToggleTransit}
              filters={transitFilters}
              onFilterChange={onTransitFilterChange}
            />
          </div>
        </div>
      )}

      {/*  Discovery mode  */}
      {hasStart && discoveryMode && (
        <div className="sidebar-content" style={{ paddingTop: "8px" }}>
          <DiscoverySearchBar
            onSearch={onDiscoverySearch}
            loading={discoveryLoading}
            startLocation={startLocation}
          />
          {discoveryError && (
            <div className="error-box"><AlertCircle size={14} />{discoveryError}</div>
          )}
          {discoveryMeta && (
            <div className="discovery-meta-box">
              <Sparkles size={13} style={{ flexShrink: 0, marginTop: 1 }} />
              <span>
                <strong>Interpreted as: </strong>
                {[
                  ...(discoveryMeta.categories || []),
                  ...(discoveryMeta.suggested_categories || []),
                ].join(", ") || "general walk"}
                {discoveryMeta.attributes?.length > 0 && (
                  <span> · {discoveryMeta.attributes.join(", ")}</span>
                )}
              </span>
            </div>
          )}
        </div>
      )}

      {/*  No start yet  */}
      {!hasStart && (
        <div className="sidebar-placeholder">
          <div className="placeholder-icon"><MapPin size={26} /></div>
          <div className="placeholder-text">
            Search for a location above to get started
          </div>
        </div>
      )}

      {/*  User footer (always at bottom) ─ */}
      <div style={{ flex: 1 }} />
      <UserFooter />
    </div>
  );
}

/* Generate a smooth arc between two lat/lon points as an array of [lat, lon] positions */
function generateArc(lat1, lon1, lat2, lon2, numPoints = 50) {
  const points = [];
  for (let i = 0; i <= numPoints; i++) {
    const t = i / numPoints;
    let lat = lat1 + (lat2 - lat1) * t;
    let lon = lon1 + (lon2 - lon1) * t;
    // Perpendicular bulge peaks at midpoint, zero at endpoints
    const bulge = Math.sin(Math.PI * t) * 0.12;
    const dLat = lat2 - lat1;
    const dLon = lon2 - lon1;
    lat += -dLon * bulge;
    lon +=  dLat * bulge;
    points.push([lat, lon]);
  }
  return points;
}

function MultimodalLegsRenderer({ route, lineStyle }) {
  if (!route?.legs) return null;

  return route.legs.map((leg, index) => {
    // Walk and walk_loop legs — identical style to pure walking routes
    if (leg.type === 'walk' || leg.type === 'walk_loop') {
      let positions;
      if (leg.coordinates?.length > 0) {
        positions = leg.coordinates.map(c => [c[1], c[0]]);
      } else if (leg.geometry?.coordinates?.length > 0) {
        positions = leg.geometry.coordinates.map(c => [c[1], c[0]]);
      } else if (leg.from && leg.to) {
        positions = [[leg.from.lat, leg.from.lon], [leg.to.lat, leg.to.lon]];
      }
      if (!positions?.length) return null;
      const style = lineStyle(0.95, 0, true);
      return (
        <Polyline
          key={`leg-${index}`}
          positions={positions}
          pathOptions={style}
        />
      );
    }

    // Transit legs — smooth teal arc between boarding and alighting stop
    if (leg.type === 'transit') {
      if (!leg.from || !leg.to) return null;
      const arcPositions = generateArc(
        leg.from.lat, leg.from.lon,
        leg.to.lat,   leg.to.lon,
        50
      );
      return (
        <Polyline
          key={`leg-${index}`}
          positions={arcPositions}
          pathOptions={{ color: '#0d9488', weight: 4, opacity: 0.95, dashArray: '8, 5', lineCap: 'round' }}
        >
          <Popup>
            <div>
              <strong>{leg.route_short_name} → {leg.headsign}</strong><br />
              {leg.from_stop_name} → {leg.to_stop_name}<br />
              Dep {leg.depart_time} · Arr {leg.arrive_time}
            </div>
          </Popup>
        </Polyline>
      );
    }

    return null;
  });
}

/*  Main MapView  */
export default function MapView() {
  const { isAuthenticated, authFetch } = useAuth();
  const mapRef = useRef(null);
  const [mapReady, setMapReady] = useState(false);
  const [startLocation, setStartLocation] = useState(null);
  const [timeMin, setTimeMin] = useState(60);
  const [pace] = useState(80);
  const [loop, setLoop] = useState(false);
  const [nearKind, setNearKind] = useState("none");
  const [routes, setRoutes] = useState(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const [selectedRoute, setSelectedRoute] = useState(null);
  const [selectedRouteIndex, setSelectedRouteIndex] = useState(null);

  const [includeTransit, setIncludeTransit] = useState(false);
  const [transitEnabled, setTransitEnabled] = useState(false);
  const [transitFilters, setTransitFilters] = useState({ showBus: true, showTram: true, showTrain: true });
  const [selectedStop, setSelectedStop] = useState(null);
  const [selectedPOI, setSelectedPOI] = useState(null);
  const [showHistoryPanel, setShowHistoryPanel] = useState(false);

  const [discoveryMode, setDiscoveryMode] = useState(false);
  const [currentHistoryId, setCurrentHistoryId] = useState(null);
  const [discoveryRoutes, setDiscoveryRoutes] = useState(null);
  const [discoveryLoading, setDiscoveryLoading] = useState(false);
  const [discoveryError, setDiscoveryError] = useState(null);
  const [discoveryMeta, setDiscoveryMeta] = useState(null);
  const [discoverySearchCount, setDiscoverySearchCount] = useState(0);
  const [seenPoiIds, setSeenPoiIds] = useState([]);
  const [seenDestinationStops, setSeenDestinationStops] = useState([]);
  const [standardSeenPoiIds, setStandardSeenPoiIds] = useState([]);
  const [standardSeenDestinationStops, setStandardSeenDestinationStops] = useState([]);

  const startIcon = useMemo(() => createStartIcon(), []);

  useEffect(() => {
    setSeenPoiIds([]);
    setSeenDestinationStops([]);
    setStandardSeenPoiIds([]);
    setStandardSeenDestinationStops([]);
  }, [startLocation]);

  const handleStopClick      = useCallback((stop) => setSelectedStop(stop), []);
  const handleClosePanel     = useCallback(() => setSelectedStop(null), []);
  const handlePOIClick       = useCallback((poi) => setSelectedPOI(poi), []);
  const handleClosePOIPanel  = useCallback(() => setSelectedPOI(null), []);
  const handleShowHistory    = useCallback(() => setShowHistoryPanel(true), []);
  const handleCloseHistory   = useCallback(() => setShowHistoryPanel(false), []);

  const handleDiscoverySearch = useCallback(async ({ query, time_min, route_type, include_multi_poi }) => {
    if (!startLocation) return;
    setDiscoveryLoading(true); setDiscoveryError(null);
    setDiscoveryRoutes(null); setRoutes(null);
    setSelectedRoute(null); setSelectedRouteIndex(null);
    setDiscoverySearchCount((c) => c + 1);
    try {
      const data = await discoverRoutes({
        query, lat: startLocation.lat, lon: startLocation.lng,
        time_min, k: 3, seen_poi_ids: seenPoiIds,
        route_type, include_multi_poi, seen_destination_stops: seenDestinationStops,
      });
      setDiscoveryRoutes(data.routes || []);
      setDiscoveryMeta(data.query_interpretation || null);
      const newIds = data.shown_poi_ids || data.meta?.shown_poi_ids || [];
      if (newIds.length > 0) setSeenPoiIds((prev) => [...new Set([...prev, ...newIds])]);
      const newStops = data.shown_destination_stops || [];
      if (newStops.length > 0) setSeenDestinationStops((prev) => [...new Set([...prev, ...newStops])]);
      if (data.routes?.length > 0) {
        setRoutes({ routes: data.routes, meta: data.meta });
        setSelectedRoute(data.routes[0]); setSelectedRouteIndex(0);
      }
    } catch (e) {
      setDiscoveryError(e.message || "Discovery failed");
    } finally { setDiscoveryLoading(false); }
  }, [startLocation, seenPoiIds, seenDestinationStops]);

  const handleRouteSelectFromHistory = useCallback((route) => {
    const restoredRoutes = route.geojson; 
    setRoutes(restoredRoutes);
    const firstRoute = restoredRoutes?.routes?.[0] ?? null;
    setSelectedRoute(firstRoute);
    setSelectedRouteIndex(firstRoute ? 0 : null);
    if (route.metadata?.start_location) {
      const coords = firstRoute?.geometry?.coordinates?.[0];
      setStartLocation({
        lat: coords ? coords[1] : 53.48,
        lng: coords ? coords[0] : -2.24,
        label: route.metadata.start_location,
      });
    }
    setShowHistoryPanel(false);
  }, []);

  
  const lineStyle = useCallback((score, idx, isSelected) => ({
    weight:  isSelected ? 7 : 5 - Math.min(idx, 3),
    opacity: isSelected ? 1 : 0.7,
    color:   score > 0.94 ? "#10b981" : score > 0.9 ? "#0d9488" : "#6b7280",
  }), []);

  const fetchRoutes = useCallback(async () => {
    if (!startLocation) return;
    setLoading(true); setErr(""); setSelectedRoute(null);
    try {
      const res = await fetch("/api/routes/multimodal-suggest/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          lat: startLocation.lat, lon: startLocation.lng,
          time_min: timeMin, pace, max_walk_m: 600,
          include_transit: includeTransit, include_circular: loop, is_loop: loop,
          modes: ["bus", "tram", "train"], k: 3,
          seen_poi_ids: standardSeenPoiIds,
          seen_destination_stops: standardSeenDestinationStops,
        }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setRoutes(data);
      if (data?.routes?.length > 0) setSelectedRoute(data.routes[0]);
      const newPoiIds = data.shown_poi_ids || [];
      if (newPoiIds.length > 0) setStandardSeenPoiIds((prev) => [...new Set([...prev, ...newPoiIds])]);
      const newStops = data.shown_destination_stops || [];
      if (newStops.length > 0) setStandardSeenDestinationStops((prev) => [...new Set([...prev, ...newStops])]);
      try {
        const authFetchArg = isAuthenticated ? authFetch : null;
        await createRouteHistory({
          start_location: startLocation.label,
          target_distance_m: Math.round(timeMin * pace),
          is_loop: loop,
          routes_geojson: data,
          route_count: data?.routes?.length ?? 0,
        }, authFetchArg);
      } catch (e) {
        console.warn('History write failed (non-fatal):', e);
      }
    } catch (e) {
      setErr(e.message || "Failed to fetch routes"); setRoutes(null);
    } finally { setLoading(false); }
  }, [startLocation, timeMin, pace, includeTransit, loop, standardSeenPoiIds, standardSeenDestinationStops]);

  const fetchWalkingRoutes = useCallback(async () => {
    if (!startLocation) return;
    setLoading(true); setErr(null);
    try {
      const res = await fetch(
        "/api/routes/suggest/?" +
          new URLSearchParams({
            lat: startLocation.lat, lon: startLocation.lng,
            time_min: timeMin, pace_m_per_min: pace, loop,
            near_poi_kind: nearKind !== "none" ? nearKind : "", k: 5,
            seen_poi_ids: JSON.stringify(standardSeenPoiIds),
          })
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const unifiedRoutes = {
        routes: data.features.map((f) => ({ type: "walking", geometry: f.geometry, properties: f.properties })),
        meta: data.meta,
      };
      setRoutes(unifiedRoutes);
      if (unifiedRoutes.routes.length > 0) setSelectedRoute(unifiedRoutes.routes[0]);
      const newPoiIds = data.meta?.shown_poi_ids || [];
      if (newPoiIds.length > 0) setStandardSeenPoiIds((prev) => [...new Set([...prev, ...newPoiIds])]);
      try{
        const authFetchArg = isAuthenticated ? authFetch : null;
        await createRouteHistory({
          start_location: startLocation.label,
          target_distance_m: Math.round(timeMin * pace),
          is_loop: loop,
          routes_geojson: unifiedRoutes,
          route_count: unifiedRoutes.routes.length,
        }, authFetchArg);
      } catch(e){
        console.warn('History write failed:', e);
      }
    } catch (e) {
      setErr(e.message || "Failed to fetch walking routes"); setRoutes(null);
    } finally { setLoading(false); }
  }, [startLocation, timeMin, pace, loop, nearKind, standardSeenPoiIds]);

  const handleSuggest = useCallback(() => {
    includeTransit ? fetchRoutes() : fetchWalkingRoutes();
  }, [includeTransit, fetchRoutes, fetchWalkingRoutes]);

  const handleRouteSelect = useCallback((route, index) => {
    setSelectedRoute(route); setSelectedRouteIndex(index ?? null);
  }, []);

  const getRouteType = useCallback((route) => {
    if (route?.type === "multimodal" || route?.type === "circular-multimodal") return "multimodal";
    if (route?.type === "walking") return "walking";
    if (route?.legs && route.legs.length > 0) return "multimodal";
    return "walking";
  }, []);

  const walkingRoutesForMap = useMemo(() => {
    if (!routes?.routes) return null;
    const walkingFeatures = routes.routes
      .map((r, originalIdx) => ({ r, originalIdx }))
      .filter(({ r }) =>
        r.geometry && !r.legs &&
        (r.type === "walking" || r.route_type === "poi-targeted" ||
         r.route_type === "multi-poi" || r.route_type === "one-way-via" ||
         r.route_type === "linear-feature")
      )
      .map(({ r, originalIdx }) => ({
        type: "Feature", geometry: r.geometry,
        properties: { ...(r.properties || {}), _routeIndex: originalIdx },
      }));
    if (walkingFeatures.length === 0) return null;
    return { type: "FeatureCollection", features: walkingFeatures };
  }, [routes]);

  return (
    <div className="map-view">
      <Sidebar
        startLocation={startLocation}
        timeMin={timeMin} setTimeMin={setTimeMin}
        loop={loop} setLoop={setLoop}
        nearKind={nearKind} setNearKind={setNearKind}
        onSuggest={handleSuggest} loading={loading}
        routes={routes} error={err}
        transitEnabled={transitEnabled} onToggleTransit={setTransitEnabled}
        transitFilters={transitFilters}
        onTransitFilterChange={(key, value) => setTransitFilters((prev) => ({ ...prev, [key]: value }))}
        onShowHistory={handleShowHistory}
        includeTransit={includeTransit} onIncludeTransitChange={setIncludeTransit}
        discoveryMode={discoveryMode} onToggleDiscovery={() => setDiscoveryMode((m) => !m)}
        onDiscoverySearch={handleDiscoverySearch}
        discoveryLoading={discoveryLoading} discoveryError={discoveryError} discoveryMeta={discoveryMeta}
      />

      <div className="map-container">
        <MapContainer center={[53.48, -2.24]} zoom={13} style={{ height: "100%", width: "100%" }}>
          <MapBinder onReady={(m) => { mapRef.current = m; setMapReady(true); }} />
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/">OSM</a>'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />

          {startLocation && (
            <Marker position={[startLocation.lat, startLocation.lng]} icon={startIcon}>
              <Popup>
                <div className="popup-title">Start</div>
                <div className="popup-text">{startLocation.label}</div>
              </Popup>
            </Marker>
          )}

          {walkingRoutesForMap?.features?.length > 0 && (
            <>
              <MapFitter routes={walkingRoutesForMap} />
              {walkingRoutesForMap.features.map((feature, idx) => {
                const coords = feature.geometry.coordinates.map(([lng, lat]) => [lat, lng]);
                const isSelected = selectedRouteIndex === feature.properties._routeIndex;
                const style = lineStyle(feature.properties?.score || 0, idx, isSelected);
                const props = feature.properties;
                const routeLabel =
                  props.route_type === "linear-feature"
                    ? `${props.route_feature ? props.route_feature.charAt(0).toUpperCase() + props.route_feature.slice(1) : "Waterway"} Walk`
                    : props.route_type === "one-way-via"
                    ? `To ${props.destination?.name || props.destination?.label || "destination"}`
                    : props.target_poi_name
                    ? `To ${props.target_poi_name}`
                    : props.pois?.length > 0
                    ? props.pois.map((p) => p.name).join(" → ")
                    : props.end_poi_name
                    ? `To ${props.end_poi_name}`
                    : `Route ${idx + 1}`;
                const distKm = ((props.total_length_m || props.length_m || 0) / 1000).toFixed(2);
                return (
                  <Polyline key={idx} positions={coords} pathOptions={style}>
                    <Popup>
                      <div className="route-popup">
                        <div className="popup-title">{routeLabel}</div>
                        <div className="popup-text">{distKm} km</div>
                        {props.score != null && <div className="popup-text">Score: {props.score?.toFixed(2)}</div>}
                        {props.target_poi_category && <div className="popup-text">{props.target_poi_category}</div>}
                      </div>
                    </Popup>
                  </Polyline>
                );
              })}
            </>
          )}

         {selectedRoute && getRouteType(selectedRoute) === "multimodal" && (
            <>
              <MultiModalFitter route={selectedRoute} />
              <MultimodalLegsRenderer route={selectedRoute} lineStyle={lineStyle} />
            </>
          )}

          {!walkingRoutesForMap && selectedRoute && getRouteType(selectedRoute) === "multimodal" && startLocation && (
            <MapFitterPoints
              points={[
                [startLocation.lat, startLocation.lng],
                ...(selectedRoute.legs || [])
                  .filter((l) => l.to?.lat && l.to?.lon)
                  .map((l) => [l.to.lat, l.to.lon]),
              ]}
            />
          )}

          <PoisNearLayer enabled cats={Object.keys(POI_CATEGORY_STYLES)} radiusM={800} limit={40} onPOIClick={handlePOIClick} />
          <TransitLayer enabled={transitEnabled} filters={transitFilters} onStopClick={handleStopClick} />
        </MapContainer>

        {selectedStop && <NextDeparturesPanel stop={selectedStop} onClose={handleClosePanel} />}
        {selectedPOI && <POIDetailsPanel poi={selectedPOI} onClose={handleClosePOIPanel} userLocation={startLocation} />}
        <CenteredSearchBar onStartChange={setStartLocation} />
        {showHistoryPanel && (
          <RouteHistoryPanel onRouteSelect={handleRouteSelectFromHistory} onClose={handleCloseHistory} />
        )}
      </div>

      {routes?.routes && routes.routes.length > 0 && (
        <RoutesBottomSheet
          key={discoverySearchCount}
          routes={routes.routes}
          onRouteSelect={handleRouteSelect}
          selectedRoute={selectedRoute}
          selectedRouteIndex={selectedRouteIndex}
          historyId={currentHistoryId}
          authFetch={isAuthenticated ? authFetch : null}
        />
      )}
    </div>
  );
}

/* POI Layer */
async function fetchPoisNear({ lat, lon, radiusM, cats, limit }) {
  const qs = new URLSearchParams({
    lat: String(lat), lon: String(lon),
    radius_m: String(radiusM), cats: cats.join(","), limit: String(limit),
  });
  const res = await fetch(`/pois/near?${qs.toString()}`);
  if (!res.ok) throw new Error(`failed: ${res.status}`);
  return res.json();
}

function PoisNearLayer({ cats, radiusM, limit, enabled, onPOIClick }) {
  const [features, setFeatures] = useState([]);
  const fetchTimer = useRef(null);
  const abortRef   = useRef(null);
  const map = useMapEvents({
    moveend: () => enabled && debouncedFetch(),
    zoomend: () => enabled && debouncedFetch(),
  });

  function debouncedFetch() {
    if (fetchTimer.current) clearTimeout(fetchTimer.current);
    fetchTimer.current = setTimeout(doFetch, 400);
  }

  async function doFetch() {
    if (abortRef.current) abortRef.current.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const c = map.getCenter();
      const gj = await fetchPoisNear({ lat: c.lat, lon: c.lng, radiusM, cats, limit });
      if (!controller.signal.aborted) setFeatures(gj.features || []);
    } catch (e) {
      if (e.name !== "AbortError") console.warn("POI fetch failed:", e);
    }
  }

  useEffect(() => {
    if (enabled) doFetch();
    return () => {
      if (fetchTimer.current) clearTimeout(fetchTimer.current);
      if (abortRef.current) abortRef.current.abort();
    };
    // eslint-disable-next-line
  }, [enabled]);

  return (
    <LayerGroup>
      {features.map((f) => {
        const [lon, lat] = f.geometry.coordinates;
        const p = f.properties || {};
        return (
          <Marker key={`poi-${p.id}`} position={[lat, lon]} icon={createPOIIcon(p.category)}>
            <Popup>
              <div className="popup-title">{p.name || "Unnamed"}</div>
              <div className="popup-text">{p.category}</div>
              {onPOIClick && (
                <button
                  onClick={() => onPOIClick(f)}
                  style={{
                    marginTop: "8px", padding: "6px 12px",
                    backgroundColor: "var(--color-primary)", color: "white",
                    border: "none", borderRadius: "6px",
                    cursor: "pointer", width: "100%",
                    fontSize: "12px", fontFamily: "inherit", fontWeight: 600,
                  }}
                >
                  View Details
                </button>
              )}
            </Popup>
          </Marker>
        );
      })}
    </LayerGroup>
  );
}