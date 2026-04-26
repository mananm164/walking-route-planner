/**
 * Route History & Saved Routes Management
 * Handles saving/loading routes from browser localStorage
 */

const HISTORY_KEY = 'route_history';
const SAVED_KEY = 'saved_routes';
const MAX_HISTORY = 20;
const MAX_SAVED = 50;

/**
 * Generate unique ID for route
 */
function generateId() {
  return `route_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
}

/**
 * Save route to history
 * @param {Object} routeData - Route FeatureCollection with metadata
 * @param {Object} startLocation - {lat, lng, label}
 */
export function saveRouteToHistory(routeData, startLocation = null) {
  try {
    const history = getRouteHistory();
    
    const routeEntry = {
      id: generateId(),
      timestamp: new Date().toISOString(),
      geojson: routeData,
      metadata: {
        start_location: startLocation?.label || 'Unknown',
        route_count: routeData.features?.length || 0,
        target_distance_m: routeData.meta?.target_distance_m,
        is_loop: routeData.meta?.loop || false,
      }
    };

    // Add to beginning of array
    history.unshift(routeEntry);

    // Keep only last MAX_HISTORY
    const trimmed = history.slice(0, MAX_HISTORY);

    localStorage.setItem(HISTORY_KEY, JSON.stringify(trimmed));
    
    return routeEntry.id;
  } catch (error) {
    console.error('Failed to save route to history:', error);
    return null;
  }
}

/**
 * Get all routes from history
 * @returns {Array} Array of route entries
 */
export function getRouteHistory() {
  try {
    const stored = localStorage.getItem(HISTORY_KEY);
    return stored ? JSON.parse(stored) : [];
  } catch (error) {
    console.error('Failed to load route history:', error);
    return [];
  }
}

/**
 * Get specific route by ID from history
 * @param {string} id - Route ID
 * @returns {Object|null} Route entry or null
 */
export function getRouteById(id) {
  const history = getRouteHistory();
  return history.find(route => route.id === id) || null;
}

/**
 * Delete route from history
 * @param {string} id - Route ID to delete
 */
export function deleteRouteFromHistory(id) {
  try {
    const history = getRouteHistory();
    const filtered = history.filter(route => route.id !== id);
    localStorage.setItem(HISTORY_KEY, JSON.stringify(filtered));
    return true;
  } catch (error) {
    console.error('Failed to delete route:', error);
    return false;
  }
}

/**
 * Clear all route history
 */
export function clearRouteHistory() {
  try {
    localStorage.removeItem(HISTORY_KEY);
    return true;
  } catch (error) {
    console.error('Failed to clear history:', error);
    return false;
  }
}


/**
 * Save route to favorites with custom name
 * @param {Object} routeData - Route FeatureCollection
 * @param {Object} startLocation - {lat, lng, label}
 * @param {string} name - Custom name for the route
 * @param {Array} tags - Optional tags for categorization
 * @returns {string|null} Route ID or null on failure
 */
export function saveRouteToFavorites(routeData, startLocation, name = '', tags = []) {
  try {
    const saved = getSavedRoutes();
    
    // Check limit
    if (saved.length >= MAX_SAVED) {
      throw new Error(`Maximum of ${MAX_SAVED} saved routes reached. Delete some to save more.`);
    }
    
    const routeEntry = {
      id: generateId(),
      name: name || `Route from ${startLocation?.label || 'Unknown'}`,
      tags: tags || [],
      timestamp: new Date().toISOString(),
      geojson: routeData,
      metadata: {
        start_location: startLocation?.label || 'Unknown',
        route_count: routeData.features?.length || 0,
        target_distance_m: routeData.meta?.target_distance_m,
        is_loop: routeData.meta?.loop || false,
      }
    };

    // Add to saved routes
    saved.unshift(routeEntry);

    localStorage.setItem(SAVED_KEY, JSON.stringify(saved));
    
    return routeEntry.id;
  } catch (error) {
    console.error('Failed to save route to favorites:', error);
    throw error;
  }
}

/**
 * Get all saved routes
 * @returns {Array} Array of saved route entries
 */
export function getSavedRoutes() {
  try {
    const stored = localStorage.getItem(SAVED_KEY);
    return stored ? JSON.parse(stored) : [];
  } catch (error) {
    console.error('Failed to load saved routes:', error);
    return [];
  }
}

/**
 * Get specific saved route by ID
 * @param {string} id - Route ID
 * @returns {Object|null} Route entry or null
 */
export function getSavedRouteById(id) {
  const saved = getSavedRoutes();
  return saved.find(route => route.id === id) || null;
}

/**
 * Update saved route name/tags
 * @param {string} id - Route ID
 * @param {Object} updates - {name, tags}
 * @returns {boolean} Success status
 */
export function updateSavedRoute(id, updates) {
  try {
    const saved = getSavedRoutes();
    const index = saved.findIndex(route => route.id === id);
    
    if (index === -1) return false;
    
    if (updates.name !== undefined) {
      saved[index].name = updates.name;
    }
    if (updates.tags !== undefined) {
      saved[index].tags = updates.tags;
    }
    
    localStorage.setItem(SAVED_KEY, JSON.stringify(saved));
    return true;
  } catch (error) {
    console.error('Failed to update saved route:', error);
    return false;
  }
}

/**
 * Delete saved route
 * @param {string} id - Route ID to delete
 */
export function deleteSavedRoute(id) {
  try {
    const saved = getSavedRoutes();
    const filtered = saved.filter(route => route.id !== id);
    localStorage.setItem(SAVED_KEY, JSON.stringify(filtered));
    return true;
  } catch (error) {
    console.error('Failed to delete saved route:', error);
    return false;
  }
}

/**
 * Clear all saved routes
 */
export function clearSavedRoutes() {
  try {
    localStorage.removeItem(SAVED_KEY);
    return true;
  } catch (error) {
    console.error('Failed to clear saved routes:', error);
    return false;
  }
}

/**
 * Check if a route is already saved
 * @param {string} id - Route ID from history
 * @returns {boolean} True if saved
 */
export function isRouteSaved(id) {
  const saved = getSavedRoutes();
  return saved.some(route => route.id === id);
}


/**
 * Format timestamp for display
 * @param {string} timestamp - ISO timestamp
 * @returns {string} Formatted string
 */
export function formatTimestamp(timestamp) {
  const date = new Date(timestamp);
  const now = new Date();
  const diffMs = now - date;
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffMins < 1) return 'Just now';
  if (diffMins < 60) return `${diffMins} min ago`;
  if (diffHours < 24) return `${diffHours} hour${diffHours > 1 ? 's' : ''} ago`;
  if (diffDays < 7) return `${diffDays} day${diffDays > 1 ? 's' : ''} ago`;
  
  return date.toLocaleDateString();
}