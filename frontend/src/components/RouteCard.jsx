import React from "react";

export default function RouteCard({ route, index, isSelected, onClick, startLocation, onSaveSuccess }) {
  const props = route.properties || {};
  
  // Handle both loop and non-loop routes
  const lengthMeters = props.total_length_m || props.length_m || 0;
  const lengthKm = (lengthMeters / 1000).toFixed(2);
  
  // Calculate time from duration_s
  const durationSeconds = props.duration_s || 0;
  const timeMin = Math.round(durationSeconds / 60);
  
  // Cap score at 100%
  const score = Math.min(props.score || 0, 1.0);
  const scorePercent = Math.round(score * 100);
  
  // POI information — support both standard routes (end_poi_name) and discovery routes (target_poi_name)
  const endPoiName = props.end_poi_name || props.target_poi_name;
  const endPoiCategory = props.end_poi_category || props.target_poi_category;
  const destinationPoiId = props.destination_poi_id || props.target_poi_id;
  
  // Route type
  const isLoop = props.route_type === 'loop';

  // Determine color based on score
  const getScoreColor = () => {
    if (score > 0.94) return "#10b981"; // green
    if (score > 0.9) return "#3b82f6"; // blue
    return "#6b7280"; // gray
  };

  // Get emoji for category
  const getCategoryEmoji = (category) => {
    const emojiMap = {
      pub: "🍺",
      cafe: "☕",
      park: "🌳",
      restaurant: "🍽️",
      bar: "🍸",
    };
    return emojiMap[category] || "📍";
  };

  return (
    <div
      className={`route-card ${isSelected ? "selected" : ""}`}
      onClick={onClick}
    >
      <div className="route-card-left" style={{ backgroundColor: getScoreColor() }}>
        <div className="route-card-number">{index + 1}</div>
      </div>
      
      <div className="route-card-content">
        <div className="route-card-title">
          {endPoiName || destinationPoiId ? (
            <>
              <span className="route-card-emoji">{getCategoryEmoji(endPoiCategory)}</span>
              <span className="route-card-name">{endPoiName || 'POI Destination'}</span>
            </>
          ) : (
            `Route ${index + 1}`
          )}
          {isLoop && <span style={{ marginLeft: '8px', fontSize: '12px' }}>🔄</span>}
        </div>

        <div className="route-card-stats">
          <div className="route-card-stat">
            <span className="stat-label">Distance</span>
            <span className="stat-value">{lengthKm} km</span>
          </div>
          <div className="route-card-stat">
            <span className="stat-label">Time</span>
            <span className="stat-value">{timeMin} min</span>
          </div>
          <div className="route-card-stat">
            <span className="stat-label">Match</span>
            <span className="stat-value">{scorePercent}%</span>
          </div>
        </div>
      </div>

      {isSelected && (
        <div className="route-card-check">✓</div>
      )}
    </div>
  );
}