/**
 * RouteDirectionsAdapter.jsx
 * Adapts route data to work with existing DirectionsPanel component
 */

import React from 'react';
import DirectionsPanel from './DirectionsPanel';

export default function RouteDirectionsAdapter({ 
  route, 
  routeIndex, 
  startLocation,
  onClose 
}) {
  // Transform route data to match DirectionsPanel's expected format
  const props = route.properties || {};

  // Discovery routes use total_length_m; standard routes use length_m
  const distanceM = props.total_length_m || props.length_m || 0;
  const durationS = props.duration_s || props.estimated_time_s || 0;

  // Discovery routes store directions in different places depending on route type.
  // Fall through each location in order of specificity.
  const directions =
    props.directions ||
    props.outbound_directions ||
    props.return_directions ||
    [];

  const adaptedRoute = {
    properties: {
      from: {
        name: startLocation?.label || 'Start Point',
        coordinates: route.geometry?.coordinates?.[0] || [0, 0],
      },
      to: {
        name: getEndPointName(route),
        coordinates: route.geometry?.coordinates?.[route.geometry.coordinates.length - 1] || [0, 0],
      },
      
      distance_m: distanceM,
      duration_s: durationS,
      formatted_distance: distanceM > 0 ? `${(distanceM / 1000).toFixed(2)} km` : '—',
      formatted_duration: durationS > 0 ? `${Math.round(durationS / 60)} min` : '—',
      
      directions,
    },
  };

  return (
    <DirectionsPanel 
      route={adaptedRoute}
      onClose={onClose}
      onStepClick={(step, index) => {
        console.log('Step clicked:', step);
      }}
    />
  );
}

// Helper to get end point name
function getEndPointName(route) {
  const props = route.properties || {};
  
  // Discovery: POI-targeted route
  if (props.target_poi_name) {
    return props.target_poi_name;
  }

  // Discovery: multi-POI route
  if (props.pois?.length > 0) {
    return props.pois.map(p => p.name).join(' → ');
  }

  // Discovery: one-way route with via POIs
  if (props.via_pois?.length > 0) {
    const last = props.via_pois[props.via_pois.length - 1];
    return last.name || props.destination_name || 'Destination';
  }
  
  // Standard: POI at end
  if (props.end_poi_name) {
    return props.end_poi_name;
  }
  
  // Loop routes
  if (props.route_type === 'loop' || props.route_type === 'poi-targeted' || props.is_loop) {
    return 'Back to Start';
  }

  // One-way destination
  if (props.destination_name || props.destination?.name) {
    return props.destination_name || props.destination.name;
  }
  
  return 'Destination';
}