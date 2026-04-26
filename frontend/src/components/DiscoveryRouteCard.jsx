/**
 * DiscoveryRouteCard.jsx
 * Display POI-enriched discovery routes
 */

import '../styles/DiscoveryRouteCard.css';

export default function DiscoveryRouteCard({ route, onClick, isSelected }) {
  const props = route.properties || {};
  const routeType = route.route_type || props.route_type || 'poi-targeted';
  // is_loop and is_one_way are set explicitly by the backend on all discovery routes
  const isLoopRoute = props.is_loop ?? (routeType === 'poi-targeted' || routeType === 'multi-poi' || routeType === 'linear-feature');
  const isOneWayRoute = props.is_one_way ?? (routeType === 'one-way-via');
  
  // Get route info
  const distance = props.total_length_m || 0;
  const duration = props.duration_s || 0;
  const targetPoi = props.target_poi_name;
  const pois = props.pois || [];
  const viaPois = props.via_pois || [];
  const poisAlongRoute = route.pois_along_route || [];
  const score = props.poi_score || 0;
  const destination = props.destination;
  const routeFeature = props.route_feature;
  const waterwayFraction = props.waterway_fraction;
  const legs = route.legs || [];
  const isMultimodal = route.type === 'multimodal' || route.type === 'circular-multimodal' || legs.length > 0;
  const transitLegs = legs.filter(l => l.type === 'transit');
  const transitModes = [...new Set(transitLegs.map(l => l.mode).filter(Boolean))];

  // Format distance
  const distanceKm = (distance / 1000).toFixed(1);
  const durationMin = Math.round(duration / 60);

  // Total multimodal duration from legs 
  const multimodalDurationMin = legs.length > 0
    ? Math.round(legs.reduce((sum, l) => sum + (l.duration_min || 0), 0))
    : durationMin;
  
  // Capitalise a feature name for display (e.g. 'canal' → 'Canal')
  const featureLabel = (f) => f ? f.charAt(0).toUpperCase() + f.slice(1) : 'Waterway';

  // Get route type icon and label
  const getRouteTypeInfo = () => {
    if (routeType === 'poi-targeted') {
      return {
        icon: '🎯',
        label: 'Direct Route',
        description: `Walk to ${targetPoi}`
      };
    } else if (routeType === 'multi-poi') {
      return {
        icon: '🗺️',
        label: `Visit ${pois.length} Places`,
        description: pois.map(p => p.name).join(' → ')
      };
    } else if (routeType === 'one-way-via') {
      const dest = destination?.name || destination?.label || 'destination';
      if (viaPois.length > 0) {
        return {
          icon: '➡️',
          label: 'One-Way Route',
          description: `To ${dest} via ${viaPois.map(p => p.name).join(', ')}`
        };
      }
      return {
        icon: '➡️',
        label: 'One-Way Route',
        description: `Direct walk to ${dest}`
      };
    } else if (isMultimodal) {
      const modeLabel = transitModes.length > 0
        ? transitModes.map(m => m.charAt(0).toUpperCase() + m.slice(1)).join(' + ')
        : 'Transit';
      const firstTransit = transitLegs[0];
      const routeName = firstTransit?.route_short_name
        ? `${modeLabel} ${firstTransit.route_short_name}`
        : modeLabel;
      const description = firstTransit?.from_stop && firstTransit?.to_stop
        ? `${firstTransit.from_stop} → ${firstTransit.to_stop}`
        : 'Transit-assisted route';
      return {
        icon: transitModes.includes('tram') ? '🚊' : transitModes.includes('train') ? '🚂' : '🚌',
        label: `Walk + ${routeName}`,
        description,
      };
    } else if (routeType === 'linear-feature') {
      const pct = waterwayFraction != null ? ` · ${Math.round(waterwayFraction * 100)}% on ${featureLabel(routeFeature).toLowerCase()}` : '';
      return {
        icon: routeFeature === 'canal' ? '🛶' : routeFeature === 'river' ? '🌊' : '🌿',
        label: `${featureLabel(routeFeature)} Walk`,
        description: `Loop along the ${featureLabel(routeFeature).toLowerCase()}${pct}`
      };
    }
    return {
      icon: '🚶',
      label: 'Walking Route',
      description: 'Explore the area'
    };
  };

  const typeInfo = getRouteTypeInfo();

  return (
    <div 
      className={`discovery-route-card ${isSelected ? 'selected' : ''}`}
      onClick={onClick}
    >
      {/* Header */}
      <div className="discovery-card-header">
        <div className="route-type-badge">
          <span className="route-type-icon">{typeInfo.icon}</span>
          <span className="route-type-label">{typeInfo.label}</span>
        </div>
        {score > 0 && (
          <div className="route-score">
            <span className="score-value">{Math.round(score)}</span>
            <span className="score-label">/100</span>
          </div>
        )}
      </div>

      {/* Main info */}
      <div className="discovery-card-body">
        <h4 className="route-title">{typeInfo.description}</h4>
        
        <div className="route-stats">
          <div className="stat">
            <span className="stat-icon">📏</span>
            <span className="stat-value">{distanceKm} km</span>
          </div>
          <div className="stat-divider">•</div>
          <div className="stat">
            <span className="stat-icon">⏱️</span>
            <span className="stat-value">{isMultimodal ? multimodalDurationMin : durationMin} min</span>
          </div>
        </div>

        {/* Transit leg details for multimodal routes */}
        {isMultimodal && transitLegs.length > 0 && (
          <div className="transit-legs">
            {transitLegs.map((leg, i) => (
              <div key={i} className="transit-leg-detail">
                <div className="transit-leg-header">
                  <span className="transit-route-badge">
                    {leg.mode === 'tram' ? '🚊' : leg.mode === 'train' ? '🚂' : '🚌'}
                    {leg.route_short_name && (
                      <span className="transit-route-number">{leg.route_short_name}</span>
                    )}
                  </span>
                  {leg.route_long_name && (
                    <span className="transit-route-name">{leg.route_long_name}</span>
                  )}
                </div>
                {leg.from_stop && leg.to_stop && (
                  <div className="transit-stops">
                    <span className="transit-stop">{leg.from_stop}</span>
                    <span className="transit-arrow"> → </span>
                    <span className="transit-stop">{leg.to_stop}</span>
                  </div>
                )}
                <div className="transit-meta">
                  {leg.depart_time && (
                    <span className="transit-time">🕐 {leg.depart_time}</span>
                  )}
                  {leg.stops_count && (
                    <span className="transit-stops-count">{leg.stops_count} stops</span>
                  )}
                  {leg.duration_min && (
                    <span className="transit-duration">{Math.round(leg.duration_min)} min</span>
                  )}
                </div>
                {leg.headsign && (
                  <div className="transit-headsign">towards {leg.headsign}</div>
                )}
              </div>
            ))}
          </div>
        )}

        {/* One-way indicator */}
        {isOneWayRoute && !isLoopRoute && (
          <div className="one-way-indicator">
            <span className="one-way-badge">One-way · does not loop back</span>
          </div>
        )}

        {/* Waterway coverage for linear-feature routes */}
        {routeType === 'linear-feature' && waterwayFraction != null && (
          <div className="waterway-coverage">
            <div className="waterway-bar-track">
              <div
                className="waterway-bar-fill"
                style={{ width: `${Math.round(waterwayFraction * 100)}%` }}
              />
            </div>
            <span className="waterway-bar-label">
              {Math.round(waterwayFraction * 100)}% along {featureLabel(routeFeature).toLowerCase()}
            </span>
          </div>
        )}

        {/* Target POIs for multi-poi routes */}
        {pois.length > 0 && (
          <div className="route-pois-list">
            {pois.map((poi, i) => (
              <div key={i} className="poi-chip">
                <span className="poi-number">{i + 1}</span>
                <span className="poi-name">{poi.name}</span>
              </div>
            ))}
          </div>
        )}

        {/* Via POIs for one-way routes */}
        {viaPois.length > 0 && (
          <div className="route-pois-list">
            {viaPois.map((poi, i) => (
              <div key={i} className="poi-chip">
                <span className="poi-number">{i + 1}</span>
                <span className="poi-name">{poi.name || poi}</span>
              </div>
            ))}
          </div>
        )}

        {/* POIs along route */}
        {poisAlongRoute.length > 0 && (
          <div className="pois-along-route">
            <div className="pois-along-label">
              ✨ {poisAlongRoute.length} places along the way
            </div>
            <div className="pois-along-list">
              {poisAlongRoute.slice(0, 3).map((poi, i) => (
                <span key={i} className="poi-along-name">
                  {poi.name}
                </span>
              ))}
              {poisAlongRoute.length > 3 && (
                <span className="poi-along-more">
                  +{poisAlongRoute.length - 3} more
                </span>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Footer */}
      <div className="discovery-card-footer">
        <button className="view-route-btn">
          View on Map →
        </button>
      </div>
    </div>
  );
}