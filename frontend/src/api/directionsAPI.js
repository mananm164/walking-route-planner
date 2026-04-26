// frontend/src/api/directionsAPI.js
/**
 * Directions API Client
 * Handles fetching walking directions from backend
 */

const API_BASE = import.meta.env.VITE_API_BASE || '/api';

/**
 * Get walking directions between two points
 * @param {Object} from - Start location {lat, lng, name}
 * @param {Object} to - End location {lat, lng, name}
 * @returns {Promise<Object>} Route with turn-by-turn directions
 */
export async function getWalkingDirections(from, to) {
  try {
    const response = await fetch(`${API_BASE}/routes/directions`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        from,
        to,
      }),
    });

    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.error || `HTTP ${response.status}`);
    }

    return await response.json();
  } catch (error) {
    console.error('Error fetching walking directions:', error);
    throw error;
  }
}

/**
 * Get directions to a POI
 * @param {Object} from - Start location {lat, lng, name}
 * @param {number} poiId - POI ID
 * @returns {Promise<Object>} Route with turn-by-turn directions
 */
export async function getPOIDirections(from, poiId) {
  try {
    const response = await fetch(`${API_BASE}/routes/poi-directions`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        from,
        poi_id: poiId,
      }),
    });

    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.error || `HTTP ${response.status}`);
    }

    return await response.json();
  } catch (error) {
    console.error('Error fetching POI directions:', error);
    throw error;
  }
}

/**
 * Extract and format directions from existing route data
 * @param {Object} route - Route feature from route suggestion API
 * @returns {Object} Formatted for DirectionsPanel component
 */
export function extractRouteDirections(route) {
  const { properties, geometry } = route;
  
  // Calculate totals from directions if not provided
  const directions = properties.directions || [];
  const totalDistance = properties.length_m || properties.total_length_m || 
    directions.reduce((sum, d) => sum + (d.distance_m || 0), 0);
  const totalDuration = properties.duration_s || 
    directions.reduce((sum, d) => sum + (d.duration_s || 0), 0);
  
  // Format display strings
  const formattedDistance = totalDistance >= 1000
    ? `${(totalDistance / 1000).toFixed(1)} km`
    : `${Math.round(totalDistance)} m`;
    
  const formattedDuration = `${Math.round(totalDuration / 60)} min`;
  
  return {
    type: 'Feature',
    geometry,
    properties: {
      from: {
        name: 'Start',
        coordinates: geometry.coordinates[0],
      },
      to: {
        name: properties.end_poi_name || 'Destination',
        coordinates: geometry.coordinates[geometry.coordinates.length - 1],
      },
      distance_m: totalDistance,
      duration_s: totalDuration,
      directions: directions,
      formatted_distance: formattedDistance,
      formatted_duration: formattedDuration,
    },
  };
}

export default {
  getWalkingDirections,
  getPOIDirections,
  extractRouteDirections,
};