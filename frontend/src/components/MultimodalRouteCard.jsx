import React from 'react';
import '../styles/MultiModalRoute.css';

const MultiModalRouteCard = ({ route, onSelect, isSelected }) => {
  /**
   * Display a multi-modal route card showing transit information
   */

  // Extract key information
  const totalTime = route.total_time_minutes || 0;
  const totalWalk = route.total_walk_m || 0;
  const destination = route.destination_name || 'Unknown';
  const routeNumber = route.uses_route || '';
  const departTime = route.departure_time || '';
  const arriveTime = route.arrival_time || '';
  const numTransfers = route.num_transfers || 0;

  // Count leg types
  const walkLegs = route.legs?.filter(leg => leg.type === 'walk' || leg.type === 'walk_loop') || [];
  const transitLegs = route.legs?.filter(leg => leg.type === 'transit') || [];

  // Get first transit leg for color
  const firstTransit = transitLegs[0];
  const routeColor = firstTransit?.route_color || 'CCCCCC';

  // Format walking distance
  const formatDistance = (meters) => {
    if (meters >= 1000) {
      return `${(meters / 1000).toFixed(1)}km`;
    }
    return `${Math.round(meters)}m`;
  };

  // Get transit icon based on route type
  const getTransitIcon = () => {
    const routeName = routeNumber.toLowerCase();
    if (routeName.includes('tram') || routeName.includes('met')) {
      return '🚊';
    }
    if (routeName.includes('train')) {
      return '🚂';
    }
    return '🚌';
  };

  return (
    <div 
      className={`route-card multimodal-card ${isSelected ? 'selected' : ''}`}
      onClick={onSelect}
    >
      {/* Route type indicator */}
      <div className="route-type-badge transit">
        Transit Route
      </div>

      {/* Main info */}
      <div className="route-main-info">
        {/* Journey visualization */}
        <div className="journey-visual">
          {walkLegs.length > 0 && <span className="journey-icon">🚶</span>}
          {walkLegs.length > 0 && <span className="journey-arrow">→</span>}
          <span className="journey-icon">{getTransitIcon()}</span>
          <span className="journey-text">{routeNumber}</span>
        </div>

        {/* Time and distance */}
        <div className="route-stats">
          <div className="stat-item primary">
            <span className="stat-icon">⏱️</span>
            <span className="stat-value">{totalTime} min</span>
          </div>
          <div className="stat-item">
            <span className="stat-icon">🚶</span>
            <span className="stat-value">{formatDistance(totalWalk)}</span>
          </div>
          {numTransfers > 0 && (
            <div className="stat-item">
              <span className="stat-icon">🔄</span>
              <span className="stat-value">{numTransfers}</span>
            </div>
          )}
        </div>

        {/* Destination */}
        <div className="route-destination">
          <span className="destination-label">To:</span>
          <span className="destination-name">{destination}</span>
        </div>

        {/* Departure time */}
        {departTime && (
          <div className="route-timing">
            <span className="timing-label">Departs:</span>
            <span className="timing-value">{departTime}</span>
            {arriveTime && (
              <>
                <span className="timing-separator">→</span>
                <span className="timing-value">{arriveTime}</span>
              </>
            )}
          </div>
        )}
      </div>

      {/* Route color indicator */}
      <div 
        className="route-color-bar" 
        style={{ backgroundColor: `#${routeColor}` }}
      />
    </div>
  );
};

export default MultiModalRouteCard;