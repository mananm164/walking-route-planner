import React from 'react';
import { Polyline, Marker, Popup } from 'react-leaflet';
import L from 'leaflet';

const MultiModalMapOverlay = ({ route }) => {
  /**
   * Render a multi-modal route on the map
   * Shows walking segments and transit segments 
   */

  if (!route || !route.legs) {
    return null;
  }

  const renderLeg = (leg, index) => {
    const key = `leg-${index}`;

    // Walking leg
    if (leg.type === 'walk' || leg.type === 'walk_loop') {
      // For walk legs, use coordinates if available, otherwise draw straight line
      let positions;
      
      if (leg.coordinates && leg.coordinates.length > 0) {
        // Convert [lon, lat] to [lat, lon] for Leaflet
        positions = leg.coordinates.map(coord => [coord[1], coord[0]]);
      } else if (leg.geometry && leg.geometry.coordinates) {
        // Handle GeoJSON format
        positions = leg.geometry.coordinates.map(coord => [coord[1], coord[0]]);
      } else if (leg.from && leg.to) {
        // Fallback: straight line
        positions = [
          [leg.from.lat, leg.from.lon],
          [leg.to.lat, leg.to.lon]
        ];
      }

      if (!positions || positions.length === 0) {
        return null;
      }

      return (
        <Polyline
          key={key}
          positions={positions}
          pathOptions={{
            color: '#2563EB',
            weight: 5,
            opacity: 0.9,
            dashArray: '10, 6',
            lineCap: 'round'
          }}
        >
          <Popup>
            <div>
              <strong>🚶 Walk</strong><br />
              Distance: {leg.distance_m ? `${Math.round(leg.distance_m)}m` : 'N/A'}<br />
              Duration: {leg.duration_seconds ? `${Math.round(leg.duration_seconds / 60)} min` : 'N/A'}
            </div>
          </Popup>
        </Polyline>
      );
    }

    // Transit leg
    if (leg.type === 'transit') {
      // Get stop coordinates
      const fromStopLat = leg.from?.lat || null;
      const fromStopLon = leg.from?.lon || null;
      const toStopLat = leg.to?.lat || null;
      const toStopLon = leg.to?.lon || null;

      // If we don't have coordinates, skip
      if (!fromStopLat || !toStopLat) {
        return null;
      }

      const positions = [
        [fromStopLat, fromStopLon],
        [toStopLat, toStopLon]
      ];

      const rawColor = (leg.route_color || '').replace('#', '');
      // Reject white, near-white, or empty 
      const isInvisible = !rawColor || rawColor.toUpperCase() === 'FFFFFF' || rawColor.toUpperCase() === 'EFEFEF';
      const routeColor = isInvisible ? '#E84393' : `#${rawColor}`;

      return (
        <React.Fragment key={key}>
          <Polyline
            positions={positions}
            pathOptions={{
              color: routeColor,
              weight: 7,
              opacity: 1.0
            }}
          >
            <Popup>
              <div>
                <strong>🚌 {leg.route_short_name}</strong><br />
                {leg.route_long_name}<br />
                From: {leg.from_stop_name}<br />
                To: {leg.to_stop_name}<br />
                Depart: {leg.depart_time}<br />
                Arrive: {leg.arrive_time}
              </div>
            </Popup>
          </Polyline>

          {/* From stop marker */}
          <Marker
            position={[fromStopLat, fromStopLon]}
            icon={L.divIcon({
              className: 'transit-stop-marker',
              html: `<div class="stop-marker" style="background-color: ${routeColor}"></div>`,
              iconSize: [12, 12],
              iconAnchor: [6, 6]
            })}
          >
            <Popup>
              <div>
                <strong>{leg.from_stop_name}</strong><br />
                Depart: {leg.depart_time}
              </div>
            </Popup>
          </Marker>

          {/* To stop marker */}
          <Marker
            position={[toStopLat, toStopLon]}
            icon={L.divIcon({
              className: 'transit-stop-marker',
              html: `<div class="stop-marker" style="background-color: ${routeColor}"></div>`,
              iconSize: [12, 12],
              iconAnchor: [6, 6]
            })}
          >
            <Popup>
              <div>
                <strong>{leg.to_stop_name}</strong><br />
                Arrive: {leg.arrive_time}
              </div>
            </Popup>
          </Marker>
        </React.Fragment>
      );
    }

    return null;
  };

  return (
    <>
      {route.legs.map((leg, index) => renderLeg(leg, index))}
    </>
  );
};

export default MultiModalMapOverlay;