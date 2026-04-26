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
import { useAuth } from "../context/AuthContext";
import { geocodeSearch, geocodeReverse } from "../api/geocode";
import { createRouteHistory } from "../api/routeHistoryAPI";
import useDebouncedValue from "../hooks/useDebouncedValue";
import RoutesList from "./RoutesList";
import RouteHistoryPanel from "./HistoryPanel.jsx";
import RoutesBottomSheet from "./RoutesBottomSheet";
import MultiModalMapOverlay from "./MultiModalMapOverlay";
import "./MapView.css";
import "../styles/UserMenu.css"
import TransitLayer from "./TransitLayer";
import NextDeparturesPanel from "./NextDeparturesPanel";
import TransitControls from "./TransitControls";
import POIDetailsPanel from "./POIDetailsPanel";
import DiscoverySearchBar from "./DiscoverySearchBar";
import DiscoveryRouteCard from "./DiscoveryRouteCard";
import { discoverRoutes } from "../api/discoveryAPI";

function MapFitter({ routes }) {
  const map = useMap();

  useEffect(() => {
    if (!map || !routes?.features?.length) return;
    const group = L.featureGroup(
      routes.features.map((f) =>
        L.polyline(
          f.geometry.coordinates.map(([lng, lat]) => [lat, lng]),
          { weight: 0 }
        )
      )
    );
    const bounds = group.getBounds();
    if (bounds.isValid()) {
      map.fitBounds(bounds.pad(0.1), { animate: true });
    }
  }, [map, routes]);

  return null;
}

function MultiModalFitter({ route }) {
  const map = useMap();
  useEffect(() => {
    if (!map || !route?.legs) return;
    const points = [];
    route.legs.forEach(leg => {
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
    if (bounds.isValid()) {
      map.fitBounds(bounds.pad(0.15), { animate: true });
    }
  }, [map, points]);
  return null;
}

function MapBinder({ onReady }) {
  const map = useMap();
  useEffect(() => {
    if (map) onReady(map);
  }, [map, onReady]);
  return null;
}

function CenteredSearchBar({ startLocation, onStartChange }) {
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
        if (!abort) setError();
      } finally {
        if (!abort) setLoading(false);
      }
    }
    run();
    return () => (abort = true);
  }, [debounced]);

  useEffect(() => {
    function handleClick(e) {
      if (searchRef.current && !searchRef.current.contains(e.target)) {
        setSuggestions([]);
        setIsExpanded(false);
      }
    }
    document.addEventListener("mousedown", handleClick);
    return () => document.removeEventListener("mousedown", handleClick);
  }, []);

  function selectSuggestion(s) {
    onStartChange({ lat: s.lat, lng: s.lng, label: s.name });
    setQuery(s.name);
    setSuggestions([]);
    setIsExpanded(false);
  }

  async function useLiveLocation() {
    if (!navigator.geolocation) {
      setError("Geolocation not supported");
      return;
    }
    setError(null);
    setLoading(true);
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
          setQuery(label);
          setSuggestions([]);
          setIsExpanded(false);
        } finally {
          setLoading(false);
        }
      },
      (err) => {
        setLoading(false);
        setError(err?.message || "Location unavailable");
      }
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
          📍
        </button>

        <input
          type="text"
          placeholder="Search for a place to start..."
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setIsExpanded(true);
          }}
          onFocus={() => setIsExpanded(true)}
          className="search-input"
        />

        {query && (
          <button
            onClick={() => {
              setQuery("");
              setSuggestions([]);
              onStartChange(null);
            }}
            className="clear-btn"
          >
           Clear
          </button>
        )}
      </div>

      {isExpanded && suggestions.length > 0 && (
        <div className="suggestions-dropdown">
          {suggestions.map((s, i) => (
            <button
              key={i}
              onClick={() => selectSuggestion(s)}
              className="suggestion-item"
            >
              <div className="suggestion-name">{s.name}</div>
              <div className="suggestion-meta">
                {s.type || ""} {s.class ? `• ${s.class}` : ""}
              </div>
            </button>
          ))}
        </div>
      )}

      {loading && <div className="search-status">Searching...</div>}
      {error && <div className="search-error">{error}</div>}
    </div>
  );
}

function Sidebar({ 
  startLocation, 
  timeMin, 
  setTimeMin, 
  loop, 
  setLoop, 
  nearKind, 
  setNearKind, 
  onSuggest, 
  loading, 
  routes, 
  error,
  transitEnabled,
  onToggleTransit,
  transitFilters,
  onTransitFilterChange,
  onShowHistory,
  includeTransit,
  onIncludeTransitChange,
  discoveryMode,
  onToggleDiscovery,
  onDiscoverySearch,
  discoveryLoading,
  discoveryError,
  discoveryMeta,
}) {
  const hasStart = !!startLocation;

  return (
    <div className="sidebar">
      <div className="sidebar-header">
        <h1 className="sidebar-title">Walking Routes</h1>
        <p className="sidebar-subtitle">Find the perfect walk</p>
      </div>

      {/* Mode tabs */}
      {hasStart && (
        <div style={{
          display: 'flex',
          gap: '8px',
          padding: '0 16px 12px',
          borderBottom: '1px solid #e5e7eb',
          marginBottom: '12px',
        }}>
          <button
            onClick={() => onToggleDiscovery()}
            style={{
              flex: 1,
              padding: '8px',
              borderRadius: '8px',
              border: 'none',
              fontSize: '13px',
              fontWeight: '600',
              cursor: 'pointer',
              background: !discoveryMode ? '#3b82f6' : '#f3f4f6',
              color: !discoveryMode ? 'white' : '#6b7280',
              transition: 'all 0.15s',
            }}
          >
            🗺️ Standard
          </button>
          <button
            onClick={() => onToggleDiscovery()}
            style={{
              flex: 1,
              padding: '8px',
              borderRadius: '8px',
              border: 'none',
              fontSize: '13px',
              fontWeight: '600',
              cursor: 'pointer',
              background: discoveryMode ? '#3b82f6' : '#f3f4f6',
              color: discoveryMode ? 'white' : '#6b7280',
              transition: 'all 0.15s',
            }}
          >
            🔍 Discover
          </button>
        </div>
      )}

      {hasStart && (
        <div className="start-location-card">
          <div className="start-location-label">Starting from</div>
          <div className="start-location-text">{startLocation.label}</div>
        </div>
      )}

      {hasStart && !discoveryMode && (
        <div className="sidebar-content">
          <div className="section-title">Walk Preferences</div>

          <div className="control-group">
            <label className="control-label">Duration (minutes)</label>
            <div className="slider-control">
              <input
                type="range"
                min={10}
                max={240}
                step={5}
                value={timeMin}
                onChange={(e) => setTimeMin(Number(e.target.value))}
                className="slider"
              />
              <span className="slider-value">{timeMin}</span>
            </div>
          </div>

          <div className="control-group">
            <label className={`checkbox-card ${loop ? "checked" : ""}`}>
              <input
                type="checkbox"
                checked={loop}
                onChange={(e) => setLoop(e.target.checked)}
                className="checkbox-input"
              />
              <div className="checkbox-content">
                <div className="checkbox-title">Circular route</div>
                <div className="checkbox-subtitle">Return to starting point</div>
              </div>
              <span className="checkbox-emoji">🔄</span>
            </label>
          </div>

          <div className="control-group">
            <label className="control-label">End destination</label>
            <div className="poi-grid">
              {[
                { value: "none", label: "None", emoji: "" },
                { value: "pub", label: "Pub", emoji: "🍻" },
                { value: "cafe", label: "Cafe", emoji: "☕️" },
                { value: "park", label: "Park", emoji: "🌳" },
              ].map((opt) => (
                <button
                  key={opt.value}
                  onClick={() => setNearKind(opt.value)}
                  className={`poi-btn ${nearKind === opt.value ? "active" : ""}`}
                >
                  <span className="poi-emoji">{opt.emoji}</span>
                  <span className="poi-label">{opt.label}</span>
                </button>
              ))}
            </div>
          </div>

          {/* NEW: Include Transit Toggle */}
          <div className="control-group">
            <label className={`checkbox-card ${includeTransit ? "checked" : ""}`}>
              <input
                type="checkbox"
                checked={includeTransit}
                onChange={(e) => onIncludeTransitChange(e.target.checked)}
                className="checkbox-input"
              />
              <div className="checkbox-content">
                <div className="checkbox-title">Include Transit Routes</div>
                <div className="checkbox-subtitle">Mix walking with bus/tram options</div>
              </div>
              <span className="checkbox-emoji">🚌</span>
            </label>
          </div>

          <button
            onClick={onSuggest}
            disabled={loading}
            className={`suggest-btn ${loading ? "loading" : ""}`}
          >
            {loading ? "Finding routes..." : "Find Routes"}
          </button>

          {/* History Button */}
          <button
            onClick={onShowHistory}
            className="history-btn"
            style={{
              marginTop: '12px',
              width: '100%',
              padding: '12px',
              backgroundColor: '#f3f4f6',
              border: '2px solid #e5e7eb',
              borderRadius: '10px',
              fontSize: '14px',
              fontWeight: '600',
              color: '#374151',
              cursor: 'pointer',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: '8px',
              transition: 'all 0.2s',
            }}
            onMouseEnter={(e) => {
              e.currentTarget.style.backgroundColor = '#e5e7eb';
              e.currentTarget.style.borderColor = '#d1d5db';
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.backgroundColor = '#f3f4f6';
              e.currentTarget.style.borderColor = '#e5e7eb';
            }}
          >
            <span>🕒</span>
            <span>Route History</span>
          </button>

          {error && <div className="error-box">{error}</div>}

          {routes?.routes?.length > 0 && (
            <div className="success-box">
              Found {routes.routes.length} route{routes.routes.length !== 1 ? "s" : ""}
            </div>
          )}

          {/* Transit Controls Section */}
          <div style={{ marginTop: '24px', paddingTop: '16px', borderTop: '1px solid #e0e0e0' }}>
            <TransitControls
              transitEnabled={transitEnabled}
              onToggleTransit={onToggleTransit}
              filters={transitFilters}
              onFilterChange={onTransitFilterChange}
            />
          </div>
        </div>
      )}

      {/* ── DISCOVERY MODE PANEL ─────────────────────────────── */}
      {hasStart && discoveryMode && (
        <div className="sidebar-content" style={{ paddingTop: '8px' }}>
          <DiscoverySearchBar
            onSearch={onDiscoverySearch}
            loading={discoveryLoading}
            startLocation={startLocation}
          />
          {discoveryError && (
            <div className="error-box" style={{ marginTop: '8px' }}>{discoveryError}</div>
          )}
          {discoveryMeta && (
            <div style={{
              marginTop: '8px',
              padding: '10px 12px',
              background: '#f0f7ff',
              border: '1px solid #bfdbfe',
              borderRadius: '8px',
              fontSize: '12px',
              color: '#1e40af',
            }}>
              <strong>Interpreted as:</strong>{' '}
              {[
                ...(discoveryMeta.categories || []),
                ...(discoveryMeta.suggested_categories || []),
              ].join(', ') || 'general walk'}
              {discoveryMeta.attributes?.length > 0 && (
                <span> · {discoveryMeta.attributes.join(', ')}</span>
              )}
            </div>
          )}
        </div>
      )}

      {!hasStart && (
        <div className="sidebar-placeholder">
          <div className="placeholder-icon">📍</div>
          <div className="placeholder-text">
            Search for a location above to get started
          </div>
        </div>
      )}
    </div>
  );
}

// User Menu Component
function UserMenu() {
  const { isAuthenticated, user, logout } = useAuth();

  return (
    <div className="user-menu">
      {isAuthenticated ? (
        <div className="user-menu-authenticated">
          <span className="user-greeting">👋 {user?.username}</span>
          <button onClick={logout} className="logout-btn">
            Logout
          </button>
        </div>
      ) : (
        <div className="user-menu-anonymous">
          <Link to="/login" className="auth-link">
            Login
          </Link>
          <Link to="/register" className="auth-link auth-link-primary">
            Register
          </Link>
        </div>
      )}
    </div>
  );
}

export default function MapView() {
  const { isAuthenticated, authFetch } = useAuth();
  const mapRef = useRef(null);
  const [mapReady, setMapReady] = useState(false);
  const [startLocation, setStartLocation] = useState(null);
  const [timeMin, setTimeMin] = useState(60);
  const [pace] = useState(80); // meters per minute
  const [loop, setLoop] = useState(false);
  const [nearKind, setNearKind] = useState("none");
  const [routes, setRoutes] = useState(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const [selectedRoute, setSelectedRoute] = useState(null);
  const [selectedRouteIndex, setSelectedRouteIndex] = useState(null);  
  
  // Include transit toggle
  const [includeTransit, setIncludeTransit] = useState(false);
  
  // Transit state
  const [transitEnabled, setTransitEnabled] = useState(false);
  const [transitFilters, setTransitFilters] = useState({
    showBus: true,
    showTram: true,
    showTrain: true,
  });
  const [selectedStop, setSelectedStop] = useState(null);
  const [selectedPOI, setSelectedPOI] = useState(null);

  // History panel state
  const [showHistoryPanel, setShowHistoryPanel] = useState(false);

  // Discovery state
  const [discoveryMode, setDiscoveryMode] = useState(false);
  const [discoveryRoutes, setDiscoveryRoutes] = useState(null);
  const [discoveryLoading, setDiscoveryLoading] = useState(false);
  const [discoveryError, setDiscoveryError] = useState(null);
  const [discoveryMeta, setDiscoveryMeta] = useState(null);
  const [discoverySearchCount, setDiscoverySearchCount] = useState(0);
  const [seenPoiIds, setSeenPoiIds] = useState([]);

  // Transit handlers
  const handleStopClick = useCallback((stop) => {
    setSelectedStop(stop);
  }, []);

  const handleClosePanel = useCallback(() => {
    setSelectedStop(null);
  }, []);

  // POI handlers
  const handlePOIClick = useCallback((poi) => {
    setSelectedPOI(poi);
  }, []);

  const handleClosePOIPanel = useCallback(() => {
    setSelectedPOI(null);
  }, []);

  // History handlers
  const handleShowHistory = useCallback(() => {
    setShowHistoryPanel(true);
  }, []);

  const handleCloseHistory = useCallback(() => {
    setShowHistoryPanel(false);
  }, []);

  const handleDiscoverySearch = useCallback(async ({ query, time_min, route_type, include_multi_poi }) => {
    if (!startLocation) return;
    setDiscoveryLoading(true);
    setDiscoveryError(null);
    setDiscoveryRoutes(null);
    setRoutes(null);
    setSelectedRoute(null);
    setSelectedRouteIndex(null);
    setDiscoverySearchCount(c => c + 1);
    try {
      const data = await discoverRoutes({
        query,
        lat: startLocation.lat,
        lon: startLocation.lng,
        time_min,
        k: 3,
        seen_poi_ids: seenPoiIds,
        route_type,
        include_multi_poi,
      });
      setDiscoveryRoutes(data.routes || []);
      setDiscoveryMeta(data.query_interpretation || null);

      // Accumulate shown POI IDs so the next search excludes them
      const newIds = data.shown_poi_ids || data.meta?.shown_poi_ids || [];
      if (newIds.length > 0) {
        setSeenPoiIds(prev => [...new Set([...prev, ...newIds])]);
      }

      if (data.routes?.length > 0) {
        setRoutes({ routes: data.routes, meta: data.meta });
        setSelectedRoute(data.routes[0]);
        setSelectedRouteIndex(0);
      }
    } catch (e) {
      setDiscoveryError(e.message || 'Discovery failed');
    } finally {
      setDiscoveryLoading(false);
    }
  }, [startLocation, seenPoiIds]);

  const handleRouteSelectFromHistory = useCallback((route) => {
    // Restore route from history
    setRoutes(route.geojson);
    setSelectedRoute(route.geojson.features?.[0] || null);
    
    // Restore location if available
    if (route.metadata?.start_location) {
      setStartLocation({
        lat: route.geojson.features[0]?.geometry.coordinates[0][1] || 53.48,
        lng: route.geojson.features[0]?.geometry.coordinates[0][0] || -2.24,
        label: route.metadata.start_location,
      });
    }
    
    setShowHistoryPanel(false);
  }, []);

  const lineStyle = useCallback((score, idx, isSelected) => {
    const weight = isSelected ? 7 : 5 - Math.min(idx, 3);
    const opacity = isSelected ? 1 : 0.7;
    const color = score > 0.94 ? "#10b981" : score > 0.9 ? "#3b82f6" : "#6b7280";
    
    return {
      weight,
      opacity,
      color,
    };
  }, []);

  // UPDATED: Fetch routes using new multi-modal endpoint
  const fetchRoutes = useCallback(async () => {
    if (!startLocation) return;
    setLoading(true);
    setErr("");
    setSelectedRoute(null);

    try {
      // Call new multi-modal suggest endpoint
      const res = await fetch('/api/routes/multimodal-suggest/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          lat: startLocation.lat,
          lon: startLocation.lng,
          time_min: timeMin,
          pace: pace,
          max_walk_m: 600,
          include_transit: includeTransit,
          include_circular: loop, 
          is_loop : loop,
          modes: ['bus', 'tram', 'train'],
          k: 3
        })
      });

      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();

      console.log("🗺️ API Response:", data);
      console.log("🗺️ Routes count:", data?.routes?.length);

      setRoutes(data);
      
      // Auto-select first route
      if (data?.routes?.length > 0) {
        setSelectedRoute(data.routes[0]);
      }

    } catch (e) {
      setErr(e.message || "Failed to fetch routes");
      setRoutes(null);
    } finally {
      setLoading(false);
    }
  }, [startLocation, timeMin, pace, includeTransit, loop]);

  const fetchWalkingRoutes = useCallback(async () => {
    if (!startLocation) return;
    setLoading(true);
    setErr(null);
    try {
      const res = await fetch('/api/routes/suggest/?' + new URLSearchParams({
      lat: startLocation.lat,
      lon: startLocation.lng,
      time_min: timeMin,
      pace_m_per_min: pace,
      loop: loop,
      near_poi_kind: nearKind !== 'none' ? nearKind : '',
      k: 5
    }));
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const unifiedRoutes = {
        routes: data.features.map(feature => ({
          type: 'walking',
          geometry: feature.geometry,
          properties: feature.properties
        })),
        meta: data.meta
      };
      setRoutes(unifiedRoutes);
      if (unifiedRoutes.routes.length > 0) setSelectedRoute(unifiedRoutes.routes[0]);
    } catch (e) {
      setErr(e.message || "Failed to fetch walking routes");
      setRoutes(null);
    } finally {
      setLoading(false);
    }
  }, [startLocation, timeMin, pace, loop, nearKind]);

  const handleSuggest = useCallback(() => {
    if (includeTransit) {
      fetchRoutes();
    } else {
      fetchWalkingRoutes();
    }
  }, [includeTransit, fetchRoutes, fetchWalkingRoutes]);

  const handleRouteSelect = useCallback((route, index) => {
    setSelectedRoute(route);
    setSelectedRouteIndex(index ?? null);
  }, []);

  // Helper to detect route type
  const getRouteType = useCallback((route) => {
    if (route?.type === 'multimodal' || route?.type === 'circular-multimodal') {
      return 'multimodal';
    }
    if (route?.type === 'walking') {
      return 'walking';
    }
    if (route?.legs && route.legs.length > 0) {
      return 'multimodal';
    }
    return 'walking';
  }, []);

  // Convert walking/discovery routes to FeatureCollection for map display
  const walkingRoutesForMap = useMemo(() => {
    if (!routes?.routes) return null;
    
    const walkingFeatures = routes.routes
      .map((r, originalIdx) => ({ r, originalIdx }))
      .filter(({ r }) => r.geometry && !r.legs && (
        r.type === 'walking' ||
        r.route_type === 'poi-targeted' ||
        r.route_type === 'multi-poi' ||
        r.route_type === 'one-way-via' ||
        r.route_type === 'linear-feature'
      ))
      .map(({ r, originalIdx }) => ({
        type: 'Feature',
        geometry: r.geometry,
        properties: { ...(r.properties || {}), _routeIndex: originalIdx }
      }));
    
    if (walkingFeatures.length === 0) return null;
    
    return {
      type: 'FeatureCollection',
      features: walkingFeatures
    };
  }, [routes]);

  return (
    <div className="map-view">
      {/* User Menu */}
      <UserMenu />

      <Sidebar
        startLocation={startLocation}
        timeMin={timeMin}
        setTimeMin={setTimeMin}
        loop={loop}
        setLoop={setLoop}
        nearKind={nearKind}
        setNearKind={setNearKind}
        onSuggest={handleSuggest}
        loading={loading}
        routes={routes}
        error={err}
        transitEnabled={transitEnabled}
        onToggleTransit={setTransitEnabled}
        transitFilters={transitFilters}
        onTransitFilterChange={(key, value) => 
          setTransitFilters(prev => ({ ...prev, [key]: value }))
        }
        onShowHistory={handleShowHistory}
        includeTransit={includeTransit}
        onIncludeTransitChange={setIncludeTransit}
        discoveryMode={discoveryMode}
        onToggleDiscovery={() => setDiscoveryMode(m => !m)}
        onDiscoverySearch={handleDiscoverySearch}
        discoveryLoading={discoveryLoading}
        discoveryError={discoveryError}
        discoveryMeta={discoveryMeta}
      />

     <div className="map-container">
        <MapContainer center={[53.48, -2.24]} zoom={13} style={{ height: "100%", width: "100%" }}>
          <MapBinder onReady={(m) => { mapRef.current = m; setMapReady(true); }} />
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/">OSM</a>'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />

          {startLocation && (
            <Marker position={[startLocation.lat, startLocation.lng]}>
              <Popup>
                <div className="popup-title">Start</div>
                <div className="popup-text">{startLocation.label}</div>
              </Popup>
            </Marker>
          )}

          {/* Render walking/discovery routes */}
          {walkingRoutesForMap?.features?.length > 0 && (
            <>
              <MapFitter routes={walkingRoutesForMap} />
              {walkingRoutesForMap.features.map((feature, idx) => {
                const coords = feature.geometry.coordinates.map(([lng, lat]) => [lat, lng]);
                const isSelected = selectedRouteIndex === feature.properties._routeIndex;
                const style = lineStyle(feature.properties?.score || 0, idx, isSelected);
                
                // Build a meaningful route label
                const props = feature.properties;
                const routeLabel = props.route_type === 'linear-feature'
                  ? `${props.route_feature ? props.route_feature.charAt(0).toUpperCase() + props.route_feature.slice(1) : 'Waterway'} Walk`
                  : props.route_type === 'one-way-via'
                    ? `To ${props.destination?.name || props.destination?.label || 'destination'}`
                    : props.target_poi_name
                      ? `To ${props.target_poi_name}`
                      : props.pois?.length > 0
                        ? props.pois.map(p => p.name).join(' → ')
                        : props.end_poi_name
                          ? `To ${props.end_poi_name}`
                          : `Route ${idx + 1}`;

                const distKm = ((props.total_length_m || props.length_m || 0) / 1000).toFixed(2);

                return (
                  <Polyline key={idx} positions={coords} pathOptions={style}>
                    <Popup>
                      <div className="route-popup">
                        <div className="popup-title">{routeLabel}</div>
                        <div className="popup-text">📏 {distKm} km</div>
                        {props.score != null && (
                          <div className="popup-text">⭐ Score: {props.score?.toFixed(2)}</div>
                        )}
                        {props.target_poi_category && (
                          <div className="popup-text">📍 {props.target_poi_category}</div>
                        )}
                      </div>
                    </Popup>
                  </Polyline>
                );
              })}
            </>
          )}

          {/* Render multi-modal route */}
          {selectedRoute && getRouteType(selectedRoute) === 'multimodal' && (
            <>
              <MultiModalFitter route={selectedRoute} />
              <MultiModalMapOverlay route={selectedRoute} />
            </>
          )}

          {/* Fallback: fit map to start + multimodal destination when no walking routes to fit */}
          {!walkingRoutesForMap && selectedRoute && getRouteType(selectedRoute) === 'multimodal' && startLocation && (
            <MapFitterPoints points={[
              [startLocation.lat, startLocation.lng],
              ...(selectedRoute.legs || [])
                .filter(l => l.to?.lat && l.to?.lon)
                .map(l => [l.to.lat, l.to.lon])
            ]} />
          )}

          <PoisNearLayer enabled={true} cats={["pub", "cafe"]} radiusM={800} limit={20} onPOIClick={handlePOIClick} />
          
          {/* Transit Layer */}
          <TransitLayer
            enabled={transitEnabled}
            filters={transitFilters}
            onStopClick={handleStopClick}
          />
        </MapContainer>

        {/* Next Departures Panel */}
        {selectedStop && (
          <NextDeparturesPanel
            stop={selectedStop}
            onClose={handleClosePanel}
          />
        )}

        {/* POI Details Panel */}
        {selectedPOI && (
          <POIDetailsPanel
            poi={selectedPOI}
            onClose={handleClosePOIPanel}
            userLocation={startLocation}
          />
        )}

        <CenteredSearchBar startLocation={startLocation} onStartChange={setStartLocation} />

        {/* Route History Panel */}
        {showHistoryPanel && (
          <RouteHistoryPanel
            onRouteSelect={handleRouteSelectFromHistory}
            onClose={handleCloseHistory}
          />
        )}
      </div>

      {/* Routes Bottom Sheet — outside map-container to avoid Leaflet swallowing clicks */}
      {routes?.routes && routes.routes.length > 0 && (
        <RoutesBottomSheet
          key={discoverySearchCount}
          routes={routes.routes}
          onRouteSelect={handleRouteSelect}
          selectedRoute={selectedRoute}
          selectedRouteIndex={selectedRouteIndex}
        />
      )}

    </div>
  );
}

// POI Layer
async function fetchPoisNear({ lat, lon, radiusM, cats, limit }) {
  const qs = new URLSearchParams({
    lat: String(lat),
    lon: String(lon),
    radius_m: String(radiusM),
    cats: cats.join(","),
    limit: String(limit),
  });
  const res = await fetch(`/pois/near?${qs.toString()}`);
  if (!res.ok) throw new Error(`failed: ${res.status}`);
  return res.json();
}

function PoisNearLayer({ cats, radiusM, limit, enabled, onPOIClick }) {
  const [features, setFeatures] = useState([]);
  const fetchTimer = useRef(null);
  const abortRef = useRef(null);
  const map = useMapEvents({
    moveend: () => enabled && debouncedFetch(),
    zoomend: () => enabled && debouncedFetch(),
  });

  function debouncedFetch() {
    if (fetchTimer.current) clearTimeout(fetchTimer.current);
    fetchTimer.current = setTimeout(doFetch, 400);
  }

  async function doFetch() {
    // Cancel any in-flight request
    if (abortRef.current) abortRef.current.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const c = map.getCenter();
      const gj = await fetchPoisNear({ lat: c.lat, lon: c.lng, radiusM, cats, limit });
      if (!controller.signal.aborted) {
        setFeatures(gj.features || []);
      }
    } catch (e) {
      if (e.name !== 'AbortError') console.warn('POI fetch failed:', e);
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
          <Marker key={`poi-${p.id}`} position={[lat, lon]}>
            <Popup>
              <div className="popup-title">{p.name || "Unnamed"}</div>
              <div className="popup-text">{p.category}</div>
              {onPOIClick && (
                <button 
                  onClick={() => onPOIClick(f)}
                  style={{
                    marginTop: '8px',
                    padding: '6px 12px',
                    backgroundColor: '#3b82f6',
                    color: 'white',
                    border: 'none',
                    borderRadius: '4px',
                    cursor: 'pointer',
                    width: '100%',
                    fontSize: '13px'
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