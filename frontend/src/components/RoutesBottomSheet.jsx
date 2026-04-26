import React, { useState, useEffect, useRef } from 'react';
import {
  ChevronUp, ChevronLeft, X, MapPin, Clock, Ruler,
  Star, Bus, Train, RefreshCw, Navigation,
  ArrowRight, RotateCcw, Check, Bookmark, BookmarkCheck,
} from 'lucide-react';
import RouteDirectionsAdapter from './RouteDirectionsAdapter';
import { createSavedRoute } from '../api/routeHistoryAPI';
import '../styles/RoutesBottomSheet.css';

/* 
   RoutesBottomSheet — Three-state bottom sheet
   collapsed  -> peek strip
   expanded   -> scrollable card list
   detail     -> full breakdown of a single route
    */

const RoutesBottomSheet = ({ routes, onRouteSelect, selectedRoute, selectedRouteIndex, startLocation, authFetch }) => {
  const routeList = routes
    ? (routes.routes || (Array.isArray(routes) ? routes : []))
    : [];
  const [sheetState, setSheetState] = useState('expanded');
  const [detailRoute, setDetailRoute] = useState(null);
  const [showDirections, setShowDirections] = useState(false);
  // Per-card save state: { [index]: 'idle' | 'saving' | 'saved' | 'error' }
  const [cardSaveStatus, setCardSaveStatus] = useState({});
  // Which card index has the name input open
  const [savingIndex, setSavingIndex] = useState(null);
  const [saveName, setSaveName] = useState('');
  const scrollRef = useRef(null);

  useEffect(() => {
    if (routeList.length > 0) {
      setSheetState('expanded');
      setDetailRoute(null);
    }
  }, [routeList.length]);

  if (!routes || !routeList.length) return null;

  const getRouteType = (route) => {
    if (route.type === 'multimodal' || route.type === 'circular-multimodal') return 'multimodal';
    if (route.legs && route.legs.length > 0) return 'multimodal';
    return 'walking';
  };

  const getRouteName = (route) => {
    const props = route.properties || {};
    // For transit/multimodal: prefer the destination POI name
    if (getRouteType(route) === 'multimodal') {
      // Check pois_along_route for a relevant POI near the destination
      const poisAlong = route.pois_along_route || [];
      if (poisAlong.length > 0) return poisAlong[0].name;
      // Fall back to destination_name (stop name) only if no POI
      if (route.destination_name) return route.destination_name;
    }
    // Walking routes
    if (props.target_poi_name) return props.target_poi_name;
    if (props.pois?.length > 0) return props.pois.map(p => p.name).join(' -> ');
    if (props.end_poi_name) return props.end_poi_name;
    if (props.route_feature) return `${props.route_feature.charAt(0).toUpperCase() + props.route_feature.slice(1)} Walk`;
    return null;
  };

  const getRouteIcon = (route) => {
    const props = route.properties || {};
    // Discovery routes store route_type at the top level; standard routes in properties
    const rt = route.route_type || props.route_type;
    const isLoop = props.is_loop ?? (rt === 'poi-targeted' || rt === 'multi-poi');
    if (getRouteType(route) === 'multimodal') return '🚌';
    if (rt === 'linear-feature') {
      if (props.route_feature === 'canal') return '🛶';
      if (props.route_feature === 'river') return '🌊';
      return '🌿';
    }
    if (rt === 'one-way-via' && !isLoop) return '➡️';
    if (rt === 'multi-poi') return '🗺️';
    const cat = props.target_poi_category || props.end_poi_category || '';
    const emojiMap = { pub: '🍺', bar: '🍺', cafe: '☕', park: '🌳', restaurant: '🍽️', museum: '🏛️', gallery: '🎨' };
    return emojiMap[cat] || '🚶';
  };

  const getRouteTag = (route) => {
    const props = route.properties || {};
    const rt = route.route_type || props.route_type;
    const isLoop = props.is_loop ?? (rt === 'poi-targeted' || rt === 'multi-poi');
    if (getRouteType(route) === 'multimodal') {
      const legs = route.legs || [];
      const transitLeg = legs.find(l => l.type === 'transit');
      if (transitLeg) return `Bus ${transitLeg.route_short_name || ''}`.trim();
      return 'Transit';
    }
    if (rt === 'loop') return 'Loop';
    if (rt === 'linear-feature') return 'Waterway';
    if (rt === 'one-way-via' && !isLoop) return 'One-way';
    if (rt === 'multi-poi') return 'Multi-stop';
    if (rt === 'poi-targeted' || isLoop) return 'Walk & back';
    return 'Walking';
  };

  const getDistance = (route) => {
    const props = route.properties || {};
    const m = props.total_length_m || props.length_m || route.total_walk_m || 0;
    return m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m)} m`;
  };

  const getDuration = (route) => {
    const props = route.properties || {};
    const secs = props.duration_s || 0;
    const mins = props.duration_min || route.total_time_minutes || (secs > 0 ? Math.round(secs / 60) : 0);
    return mins > 0 ? `${mins} min` : '—';
  };


  const handleHandleClick = () => {
    setSheetState(prev => prev === 'collapsed' ? 'expanded' : 'collapsed');
  };

  const handleRouteClick = (route, index) => {
    setDetailRoute(route);
    setSheetState('detail');
    onRouteSelect(route, index);
  };

  const handleBackToList = () => {
    setSheetState('expanded');
    setDetailRoute(null);
    setShowDirections(false);
  };

  const handleCollapse = () => {
    setSheetState('collapsed');
    setDetailRoute(null);
    setShowDirections(false);
  };

  const setCardStatus = (index, status) => {
    setCardSaveStatus(prev => ({ ...prev, [index]: status }));
  };

  const handleSaveClick = (e, route, index) => {
    e.stopPropagation();
    const name = getRouteName(route) || `Route ${index + 1}`;
    setSaveName(name);
    setSavingIndex(index);
  };

  const handleCancelSave = (e) => {
    e.stopPropagation();
    setSavingIndex(null);
    setSaveName('');
  };

  const handleConfirmSave = async (e, route, index) => {
    e.stopPropagation();
    if (!saveName.trim()) return;
    setCardStatus(index, 'saving');
    setSavingIndex(null);
    try {
      const props = route.properties || {};
      await createSavedRoute({
        start_location: startLocation?.label || 'Unknown',
        target_distance_m: props.total_length_m || props.length_m || route.total_walk_m || 0,
        is_loop: props.is_loop || route.route_type === 'loop' || false,
        routes_geojson: { routes: [route], meta: {} },
        route_count: 1,
        name: saveName.trim(),
      }, authFetch);
      setCardStatus(index, 'saved');
    } catch (err) {
      console.error('Save failed:', err);
      setCardStatus(index, 'error');
      setTimeout(() => setCardStatus(index, 'idle'), 3000);
    }
  };


  return (
    <div className={`routes-bottom-sheet rbs-${sheetState}`}>

      {/* Drag handle */}
      <div className="rbs-handle" onClick={handleHandleClick}>
        <div className="rbs-handle-bar" />
      </div>

      {/*  COLLAPSED  */}
      {sheetState === 'collapsed' && (
        <div className="rbs-peek" onClick={handleHandleClick}>
          <span className="rbs-peek-title">Suggested Routes</span>
          <span className="rbs-peek-count">{routeList.length} routes</span>
          <span className="rbs-peek-chevron"><ChevronUp size={15} /></span>
        </div>
      )}

      {/*  EXPANDED: card list  */}
      {sheetState === 'expanded' && (
        <>
          <div className="rbs-header">
            <span className="rbs-title">Suggested Routes</span>
            <span className="rbs-count">{routeList.length} routes</span>
            <button className="rbs-close-btn" onClick={handleCollapse}><X size={13} /></button>
          </div>

          <div className="rbs-scroll" ref={scrollRef}>
            {routeList.map((route, index) => {
              const isSelected = selectedRouteIndex === index;
              const name = getRouteName(route) || `Route ${index + 1}`;
              const icon = getRouteIcon(route);
              const tag = getRouteTag(route);
              const distance = getDistance(route);
              const duration = getDuration(route);
              const isTransit = getRouteType(route) === 'multimodal';
              const poisAlong = route.pois_along_route || [];
              const props = route.properties || {};
              const score = props.poi_score || props.score;

              return (
                <div
                  key={index}
                  className={`rbs-route-card ${isSelected ? 'rbs-card-selected' : ''} ${isTransit ? 'rbs-card-transit' : 'rbs-card-walking'}`}
                  onClick={() => handleRouteClick(route, index)}
                >
                  {/* Left accent */}
                  <div className={`rbs-card-accent ${isTransit ? 'accent-transit' : 'accent-walk'}`} />

                  <div className="rbs-card-body">
                    {/* Top row: icon + name + tag */}
                    <div className="rbs-card-top">
                      <span className="rbs-card-icon">{icon}</span>
                      <span className="rbs-card-name">{name}</span>
                      <span className={`rbs-card-tag ${isTransit ? 'tag-transit' : 'tag-walk'}`}>{tag}</span>
                    </div>

                    {/* Stats row */}
                    <div className="rbs-card-stats">
                      <span className="rbs-card-stat"><Ruler size={11} />{distance}</span>
                      <span className="rbs-card-stat"><Clock size={11} />{duration}</span>
                      {isTransit && route.departure_time && (
                        <span className="rbs-card-stat"><Clock size={11} />{route.departure_time}</span>
                      )}
                      {score > 0 && !isTransit && (() => {
                        const pct = typeof score === 'number' && score > 1 ? Math.round(score) : Math.round(score * 100);
                        const cls = pct >= 70 ? 'score-high' : pct >= 40 ? 'score-mid' : 'score-low';
                        return (
                          <span className={`rbs-score-badge ${cls}`}>
                            <Star size={10} fill="currentColor" />{pct}%
                          </span>
                        );
                      })()}
                    </div>

                    {/* Per-card save */}
                    {savingIndex === index ? (
                      <div
                        className="rbs-card-save-row"
                        onClick={e => e.stopPropagation()}
                      >
                        <input
                          autoFocus
                          value={saveName}
                          onChange={e => setSaveName(e.target.value)}
                          onKeyDown={e => {
                            if (e.key === 'Enter') handleConfirmSave(e, route, index);
                            if (e.key === 'Escape') handleCancelSave(e);
                          }}
                          placeholder="Route name…"
                          maxLength={100}
                          className="rbs-save-input"
                        />
                        <button className="rbs-save-confirm-btn" onClick={e => handleConfirmSave(e, route, index)}>
                          <Check size={11} />
                        </button>
                        <button className="rbs-save-cancel-btn" onClick={handleCancelSave}>
                          <X size={11} />
                        </button>
                      </div>
                    ) : (
                      <button
                        className={`rbs-card-save-btn ${cardSaveStatus[index] === 'saved' ? 'saved' : ''} ${cardSaveStatus[index] === 'error' ? 'error' : ''}`}
                        onClick={e => handleSaveClick(e, route, index)}
                        title={cardSaveStatus[index] === 'saved' ? 'Saved!' : cardSaveStatus[index] === 'error' ? 'Save failed' : 'Save this route'}
                      >
                        {cardSaveStatus[index] === 'saved'
                          ? <><BookmarkCheck size={11} /> Saved</>
                          : cardSaveStatus[index] === 'saving'
                          ? '…'
                          : <><Bookmark size={11} /> Save</>}
                      </button>
                    )}

                    {/* POIs along route preview */}
                    {poisAlong.length > 0 && (
                      <div className="rbs-card-pois">
                        <span className="rbs-pois-label">Nearby:</span>
                        {poisAlong.slice(0, 3).map((p, i) => (
                          <span key={i} className="rbs-poi-chip">{p.name}</span>
                        ))}
                        {poisAlong.length > 3 && (
                          <span className="rbs-poi-more">+{poisAlong.length - 3}</span>
                        )}
                      </div>
                    )}
                  </div>

                  {/* Selection indicator */}
                  {isSelected && <div className="rbs-card-check"><Check size={12} strokeWidth={3} /></div>}
                </div>
              );
            })}
          </div>
        </>
      )}

      {/*  DETAIL ─ */}
      {sheetState === 'detail' && detailRoute && (
        <>
          <div className="rbs-header">
            <button className="rbs-back-btn" onClick={handleBackToList}><ChevronLeft size={15} />Back</button>
            <span className="rbs-title">Route Details</span>
            <button className="rbs-close-btn" onClick={handleCollapse}><X size={13} /></button>
          </div>

          <div className="rbs-scroll">
            {/* Hero card */}
            <div className="rbs-detail-hero">
              <div className="rbs-detail-hero-icon">{getRouteIcon(detailRoute)}</div>
              <div className="rbs-detail-hero-text">
                <h3 className="rbs-detail-hero-name">{getRouteName(detailRoute) || 'Route'}</h3>
                <span className={`rbs-card-tag ${getRouteType(detailRoute) === 'multimodal' ? 'tag-transit' : 'tag-walk'}`}>
                  {getRouteTag(detailRoute)}
                </span>
              </div>
            </div>

            {/* Summary chips */}
            <div className="rbs-summary-row">
              <div className="rbs-chip"><Ruler size={12} />{getDistance(detailRoute)}</div>
              <div className="rbs-chip"><Clock size={12} />{getDuration(detailRoute)}</div>
              {detailRoute.num_transfers > 0 && (
                <div className="rbs-chip"><RefreshCw size={12} />{detailRoute.num_transfers} transfer{detailRoute.num_transfers > 1 ? 's' : ''}</div>
              )}
              {detailRoute.departure_time && (
                <div className="rbs-chip"><Clock size={12} />Dep {detailRoute.departure_time}</div>
              )}
            </div>

            {/* Legs list or walking detail */}
            {detailRoute.legs && detailRoute.legs.length > 0 ? (
              <div className="rbs-legs">
                {detailRoute.legs.map((leg, i) => (
                  <LegItem key={i} leg={leg} isLast={i === detailRoute.legs.length - 1} />
                ))}
              </div>
            ) : (
              <>
                <WalkingRouteDetail route={detailRoute} />
                {detailRoute.geometry && (
                  <button className="rbs-directions-btn" onClick={() => setShowDirections(true)}>
                    <Navigation size={16} /> Step-by-step Directions
                  </button>
                )}
              </>
            )}

            {/* POIs along route */}
            {(detailRoute.pois_along_route || []).length > 0 && (
              <div className="rbs-detail-pois-section">
                <h4 className="rbs-detail-pois-title"><MapPin size={13} />Places along the way</h4>
                <div className="rbs-detail-pois-list">
                  {detailRoute.pois_along_route.map((poi, i) => (
                    <div key={i} className="rbs-detail-poi-item">
                      <span className="rbs-detail-poi-name">{poi.name}</span>
                      <span className="rbs-detail-poi-cat">{poi.category}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </>
      )}

      {/* Directions overlay */}
      {showDirections && detailRoute && (
        <RouteDirectionsAdapter
          route={detailRoute}
          routeIndex={selectedRouteIndex}
          startLocation={startLocation}
          onClose={() => setShowDirections(false)}
        />
      )}
    </div>
  );
};


/*  Leg item  */

const LegItem = ({ leg, isLast }) => {
  const getIcon = () => {
    if (leg.type === 'walk')      return <ArrowRight size={15} />;
    if (leg.type === 'walk_loop') return <RotateCcw size={15} />;
    if (leg.type === 'transit') {
      const name = (leg.route_short_name || '').toLowerCase();
      if (name.includes('tram') || name.includes('met')) return <Train size={15} />;
      if (name.includes('train'))                        return <Train size={15} />;
      return <Bus size={15} />;
    }
    return <ArrowRight size={15} />;
  };

  const getTitle = () => {
    if (leg.type === 'walk') return leg.label || 'Walk';
    if (leg.type === 'walk_loop') return 'Walking loop';
    if (leg.type === 'transit') {
      return `${leg.route_short_name || 'Bus'}${leg.headsign ? ` -> ${leg.headsign}` : ''}`;
    }
    return 'Travel';
  };

  const fmt = {
    dist: (m) => m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m)} m`,
    time: (s) => `${Math.round(s / 60)} min`,
  };

  return (
    <div className="rbs-leg">
      <div className="rbs-leg-spine">
        <div className={`rbs-leg-dot ${leg.type === 'transit' ? 'leg-dot-transit' : ''}`}>{getIcon()}</div>
        {!isLast && <div className={`rbs-leg-line ${leg.type === 'transit' ? 'leg-line-transit' : ''}`} />}
      </div>

      <div className="rbs-leg-body">
        <div className="rbs-leg-title">{getTitle()}</div>

        {(leg.type === 'walk' || leg.type === 'walk_loop') && (
          <div className="rbs-leg-meta">
            {leg.duration_seconds && <span>{fmt.time(leg.duration_seconds)}</span>}
            {leg.distance_m && (
              <><span className="rbs-dot">·</span><span>{fmt.dist(leg.distance_m)}</span></>
            )}
          </div>
        )}

        {leg.type === 'transit' && (
          <>
            <div className="rbs-transit-stops">
              <span className="rbs-stop-name">{leg.from_stop_name || '—'}</span>
              <span className="rbs-stop-arrow"><ArrowRight size={12} /></span>
              <span className="rbs-stop-name">{leg.to_stop_name || '—'}</span>
            </div>
            {(leg.depart_time || leg.arrive_time) && (
              <div className="rbs-leg-meta">
                {leg.depart_time && <span>Dep {leg.depart_time}</span>}
                {leg.arrive_time && (
                  <><span className="rbs-dot">·</span><span>Arr {leg.arrive_time}</span></>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
};


/*  Walking detail (no legs)  */

const WalkingRouteDetail = ({ route }) => {
  const props = route.properties || {};
  const km = ((props.total_length_m || props.length_m || 0) / 1000).toFixed(2);
  const mins = Math.round((props.duration_s || 0) / 60);
  const isLoop = props.route_type === 'loop' || route.route_type === 'loop';
  const poiName = props.target_poi_name || props.end_poi_name;
  const poiCategory = props.target_poi_category;

  return (
    <div className="rbs-walking-detail">
      {poiName && (
        <div className="rbs-walking-poi-banner">
          <MapPin size={14} />{poiName}{poiCategory ? ` · ${poiCategory}` : ''}
        </div>
      )}
      <div className="rbs-detail-row">
        <span className="rbs-detail-label"><Ruler size={13} />Distance</span>
        <span className="rbs-detail-value">{km} km</span>
      </div>
      <div className="rbs-detail-row">
        <span className="rbs-detail-label"><Clock size={13} />Duration</span>
        <span className="rbs-detail-value">{mins} min</span>
      </div>
      <div className="rbs-detail-row">
        <span className="rbs-detail-label">{isLoop ? <RotateCcw size={13} /> : <ArrowRight size={13} />}Type</span>
        <span className="rbs-detail-value">{isLoop ? 'Loop' : 'One-way'}</span>
      </div>
    </div>
  );
};

export default RoutesBottomSheet;