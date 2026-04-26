/**
 * Transit Utility Functions
 * Helper functions for transit data processing
 */

/**
 * Get icon name for stop type
 * @param {string} stopType - 'bus', 'tram', or 'train'
 * @returns {string} Icon name
 */
export function getStopIcon(stopType) {
  const icons = {
    bus: '🚌',
    tram: '🚊',
    train: '🚆',
  };
  return icons[stopType] || '🚏';
}

/**
 * Get color for stop type
 * @param {string} stopType - 'bus', 'tram', or 'train'
 * @returns {string} Hex color
 */
export function getStopColor(stopType) {
  const colors = {
    bus: '#0066CC',    // Blue
    tram: '#00A651',   // Green
    train: '#DC143C',  // Red
  };
  return colors[stopType] || '#666666';
}

/**
 * Get background color for stop marker
 * @param {string} stopType - 'bus', 'tram', or 'train'
 * @returns {string} Hex color
 */
export function getStopBackgroundColor(stopType) {
  const colors = {
    bus: '#E6F0FF',    // Light blue
    tram: '#E6F7ED',   // Light green
    train: '#FFE6E6',  // Light red
  };
  return colors[stopType] || '#F5F5F5';
}

/**
 * Format departure time to "in X minutes" or time string
 * @param {number} minutesUntil - Minutes until departure
 * @param {string} departureTime - Original departure time (HH:MM:SS)
 * @returns {string} Formatted string
 */
export function formatDepartureTime(minutesUntil, departureTime) {
  if (minutesUntil < 0) {
    return 'Departed';
  } else if (minutesUntil === 0) {
    return 'Due now';
  } else if (minutesUntil === 1) {
    return '1 min';
  } else if (minutesUntil <= 60) {
    return `${minutesUntil} mins`;
  } else {
    // Show time for departures more than 60 minutes away
    return departureTime.substring(0, 5); // HH:MM format
  }
}

/**
 * Get route color with fallback
 * @param {string} routeColor - 6-digit hex color from GTFS (without #)
 * @param {string} stopType - Fallback to stop type color
 * @returns {string} Hex color with #
 */
export function getRouteColor(routeColor, stopType = 'bus') {
  if (routeColor && routeColor !== 'FFFFFF') {
    return `#${routeColor}`;
  }
  return getStopColor(stopType);
}

/**
 * Get contrasting text color for a background color
 * @param {string} hexColor - Background color (with or without #)
 * @returns {string} 'white' or 'black'
 */
export function getContrastingColor(hexColor) {
  // Remove # if present
  const hex = hexColor.replace('#', '');
  
  // Convert to RGB
  const r = parseInt(hex.substr(0, 2), 16);
  const g = parseInt(hex.substr(2, 2), 16);
  const b = parseInt(hex.substr(4, 2), 16);
  
  // Calculate luminance
  const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  
  return luminance > 0.5 ? 'black' : 'white';
}

/**
 * Group departures by route
 * @param {Array} departures - Array of departure objects
 * @returns {Object} Departures grouped by route_short_name
 */
export function groupDeparturesByRoute(departures) {
  return departures.reduce((acc, departure) => {
    const routeName = departure.route_short_name || departure.route_long_name;
    if (!acc[routeName]) {
      acc[routeName] = [];
    }
    acc[routeName].push(departure);
    return acc;
  }, {});
}

/**
 * Calculate map bounds from coordinates
 * @param {Array} coordinates - Array of [lon, lat] pairs
 * @returns {Object} Bounds object {minLon, minLat, maxLon, maxLat}
 */
export function calculateBounds(coordinates) {
  if (!coordinates || coordinates.length === 0) {
    return null;
  }
  
  const lons = coordinates.map(coord => coord[0]);
  const lats = coordinates.map(coord => coord[1]);
  
  return {
    minLon: Math.min(...lons),
    minLat: Math.min(...lats),
    maxLon: Math.max(...lons),
    maxLat: Math.max(...lats),
  };
}

/**
 * Debounce function for API calls
 * @param {Function} func - Function to debounce
 * @param {number} wait - Wait time in milliseconds
 * @returns {Function} Debounced function
 */
export function debounce(func, wait) {
  let timeout;
  return function executedFunction(...args) {
    const later = () => {
      clearTimeout(timeout);
      func(...args);
    };
    clearTimeout(timeout);
    timeout = setTimeout(later, wait);
  };
}

/**
 * Check if a stop should be visible based on filters
 * @param {Object} stop - Stop object
 * @param {Object} filters - Active filters {showBus, showTram, showTrain}
 * @returns {boolean} True if stop should be visible
 */
export function isStopVisible(stop, filters) {
  const stopType = stop.properties?.stop_type || stop.stop_type;
  
  if (stopType === 'bus' && !filters.showBus) return false;
  if (stopType === 'tram' && !filters.showTram) return false;
  if (stopType === 'train' && !filters.showTrain) return false;
  
  return true;
}