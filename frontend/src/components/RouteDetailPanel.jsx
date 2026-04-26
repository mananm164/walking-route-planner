import React from 'react';
import '../styles/MultiModalRoute.css';

const RouteDetailPanel = ({ route, onClose }) => {
  /**
   * Expandable panel showing leg-by-leg route breakdown
   */

  if (!route || !route.legs) {
    return null;
  }

  const formatTime = (seconds) => {
    const mins = Math.round(seconds / 60);
    return `${mins} min`;
  };

  const formatDistance = (meters) => {
    if (meters >= 1000) {
      return `${(meters / 1000).toFixed(1)}km`;
    }
    return `${Math.round(meters)}m`;
  };

  const getLegIcon = (leg) => {
    if (leg.type === 'walk' || leg.type === 'walk_loop') {
      return '🚶';
    }
    if (leg.type === 'transit') {
      const routeName = leg.route_short_name?.toLowerCase() || '';
      if (routeName.includes('tram') || routeName.includes('met')) {
        return '🚊';
      }
      if (routeName.includes('train')) {
        return '🚂';
      }
      return '🚌';
    }
    return '•';
  };

  const getLegTitle = (leg) => {
    if (leg.type === 'walk') {
      return 'Walk to stop';
    }
    if (leg.type === 'walk_loop') {
      return 'Walking loop';
    }
    if (leg.type === 'transit') {
      return `${leg.route_short_name} - ${leg.headsign || leg.to_stop_name}`;
    }
    return 'Travel';
  };

  const getLegDetails = (leg) => {
    if (leg.type === 'walk' || leg.type === 'walk_loop') {
      return (
        <div className="leg-details">
          <span>{formatTime(leg.duration_seconds)}</span>
          <span className="detail-separator">•</span>
          <span>{formatDistance(leg.distance_m)}</span>
        </div>
      );
    }

    if (leg.type === 'transit') {
      return (
        <div className="leg-details">
          <div className="transit-stops">
            <span className="stop-name">{leg.from_stop_name}</span>
            <span className="stop-arrow">→</span>
            <span className="stop-name">{leg.to_stop_name}</span>
          </div>
          <div className="transit-times">
            <span>Depart: {leg.depart_time}</span>
            <span className="detail-separator">•</span>
            <span>Arrive: {leg.arrive_time}</span>
          </div>
        </div>
      );
    }

    return null;
  };

  return (
    <div className="route-detail-panel">
      <div className="detail-panel-header">
        <h3>Route Details</h3>
        <button className="close-button" onClick={onClose}>
          ✕
        </button>
      </div>

      <div className="detail-panel-content">
        {/* Overall stats */}
        <div className="detail-summary">
          <div className="summary-item">
            <span className="summary-label">Total Time:</span>
            <span className="summary-value">{route.total_time_minutes} min</span>
          </div>
          <div className="summary-item">
            <span className="summary-label">Walking:</span>
            <span className="summary-value">{formatDistance(route.total_walk_m)}</span>
          </div>
          {route.num_transfers > 0 && (
            <div className="summary-item">
              <span className="summary-label">Transfers:</span>
              <span className="summary-value">{route.num_transfers}</span>
            </div>
          )}
        </div>

        {/* Leg-by-leg breakdown */}
        <div className="legs-list">
          {route.legs.map((leg, index) => (
            <div key={index} className="leg-item">
              <div className="leg-icon">{getLegIcon(leg)}</div>
              <div className="leg-content">
                <div className="leg-title">{getLegTitle(leg)}</div>
                {getLegDetails(leg)}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
};

export default RouteDetailPanel;