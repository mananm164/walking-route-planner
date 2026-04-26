/**
 * Route History API Client
 */

import { getSessionId } from '../utils/sessionUtils';

const API_BASE = import.meta.env.VITE_API_BASE || '/api';

/**
 * Helper to add session_id for anonymous users
 */
function withSessionId(data = {}, authFetch) {
  // If authFetch is provided, user is authenticated
  if (authFetch) {
    return data;
  }
  
  // Add session_id for anonymous users
  return {
    ...data,
    session_id: getSessionId(),
  };
}

/**
 * Helper to add session_id to URL params for anonymous users
 */
function withSessionIdParam(authFetch) {
  if (authFetch) {
    return '';
  }
  return `session_id=${getSessionId()}`;
}


/**
 * Get route history
 * @param {Object} options - Options
 * @param {number} options.limit - Max results (default 20, max 100)
 * @param {Function} options.authFetch - Auth fetch function for authenticated users
 * @returns {Promise<Array>} History entries
 */
export async function getRouteHistory({ limit = 20, authFetch } = {}) {
  const params = new URLSearchParams({
    limit: String(limit),
  });

  // Add session_id for anonymous users
  if (!authFetch) {
    params.append('session_id', getSessionId());
  }

  const url = `${API_BASE}/routes/history/?${params.toString()}`;

  try {
    const response = authFetch 
      ? await authFetch(url)
      : await fetch(url);

    if (!response.ok) {
      throw new Error(`Failed to fetch history: ${response.status}`);
    }

    const data = await response.json();
    return data.results || [];
  } catch (error) {
    console.error('Get route history error:', error);
    throw error;
  }
}

/**
 * Create route history entry
 * @param {Object} historyData - History entry data
 * @param {Function} authFetch - Auth fetch function for authenticated users
 * @returns {Promise<Object>} Created history entry
 */
export async function createRouteHistory(historyData, authFetch) {
  const url = `${API_BASE}/routes/history/`;
  
  const body = withSessionId(historyData, authFetch);

  try {
    const response = authFetch
      ? await authFetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        })
      : await fetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });

    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.error || 'Failed to create history entry');
    }

    const data = await response.json();
    return data;
  } catch (error) {
    console.error('Create route history error:', error);
    throw error;
  }
}

/**
 * Get specific history entry
 * @param {number} id - History entry ID
 * @param {Function} authFetch - Auth fetch function for authenticated users
 * @returns {Promise<Object>} History entry
 */
export async function getRouteHistoryById(id, authFetch) {
  const params = withSessionIdParam(authFetch);
  const url = `${API_BASE}/routes/history/${id}/${params ? `?${params}` : ''}`;

  try {
    const response = authFetch
      ? await authFetch(url)
      : await fetch(url);

    if (!response.ok) {
      throw new Error(`Failed to fetch history entry: ${response.status}`);
    }

    return await response.json();
  } catch (error) {
    console.error('Get route history by ID error:', error);
    throw error;
  }
}

/**
 * Delete route from history
 * @param {number} id - History entry ID
 * @param {Function} authFetch - Auth fetch function for authenticated users
 * @returns {Promise<void>}
 */
export async function deleteRouteFromHistory(id, authFetch) {
  const params = withSessionIdParam(authFetch);
  const url = `${API_BASE}/routes/history/${id}/${params ? `?${params}` : ''}`;

  try {
    const response = authFetch
      ? await authFetch(url, { method: 'DELETE' })
      : await fetch(url, { method: 'DELETE' });

    if (!response.ok) {
      throw new Error(`Failed to delete history entry: ${response.status}`);
    }
  } catch (error) {
    console.error('Delete route history error:', error);
    throw error;
  }
}

/**
 * Clear all route history
 * @param {Function} authFetch - Auth fetch function for authenticated users
 * @returns {Promise<Object>} Result with deleted count
 */
export async function clearRouteHistory(authFetch) {
  const params = withSessionIdParam(authFetch);
  const url = `${API_BASE}/routes/history/clear/${params ? `?${params}` : ''}`;

  try {
    const response = authFetch
      ? await authFetch(url, { method: 'DELETE' })
      : await fetch(url, { method: 'DELETE' });

    if (!response.ok) {
      throw new Error(`Failed to clear history: ${response.status}`);
    }

    return await response.json();
  } catch (error) {
    console.error('Clear route history error:', error);
    throw error;
  }
}

/**
 * Get saved routes
 * @param {Object} options - Options
 * @param {string} options.tags - Filter by tags (comma-separated)
 * @param {boolean} options.isFavorite - Filter by favorite status
 * @param {Function} options.authFetch - Auth fetch function for authenticated users
 * @returns {Promise<Array>} Saved routes
 */
export async function getSavedRoutes({ tags, isFavorite, authFetch } = {}) {
  const params = new URLSearchParams();

  if (tags) params.append('tags', tags);
  if (isFavorite !== undefined) params.append('is_favorite', String(isFavorite));

  // Add session_id for anonymous users
  if (!authFetch) {
    params.append('session_id', getSessionId());
  }

  const url = `${API_BASE}/routes/saved/?${params.toString()}`;

  try {
    const response = authFetch
      ? await authFetch(url)
      : await fetch(url);

    if (!response.ok) {
      throw new Error(`Failed to fetch saved routes: ${response.status}`);
    }

    const data = await response.json();
    return data.results || [];
  } catch (error) {
    console.error('Get saved routes error:', error);
    throw error;
  }
}

/**
 * Save route from history
 * @param {number} historyId - History entry ID
 * @param {string} name - Route name
 * @param {Object} options - Additional options
 * @param {string} options.notes - Route notes
 * @param {Array} options.tags - Route tags
 * @param {boolean} options.isFavorite - Favorite status
 * @param {Function} options.authFetch - Auth fetch function for authenticated users
 * @returns {Promise<Object>} Saved route
 */
export async function saveRouteFromHistory(historyId, name, { notes = '', tags = [], isFavorite = false, authFetch } = {}) {
  const url = `${API_BASE}/routes/saved/`;

  // Validate historyId exists
  if (!historyId) {
    throw new Error('Cannot save route: No history ID found. This route may not be in the database.');
  }

  const body = withSessionId({
    history_id: historyId,
    name,
    notes,
    tags,
    is_favorite: isFavorite,
  }, authFetch);

  console.log('Saving route:', { historyId, name, body });

  try {
    const response = authFetch
      ? await authFetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        })
      : await fetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      console.error('Backend error:', JSON.stringify(errorData, null, 2));
      
      // Show helpful error message
      if (errorData.history_id) {
        throw new Error(`Invalid route: ${errorData.history_id}`);
      }
      throw new Error(errorData.error || errorData.detail || 'Failed to save route');
    }

    return await response.json();
  } catch (error) {
    console.error('Save error:', error);
    throw error;
  }
}

/**
 * Create saved route directly (without history)
 * Used when saving from suggested routes list
 * @param {Object} routeData - Complete route data
 * @param {Function} authFetch - Auth fetch function for authenticated users
 * @returns {Promise<Object>} Saved route
 */
export async function createSavedRoute(routeData, authFetch) {
  const url = `${API_BASE}/routes/saved/`;

  const body = withSessionId({
    start_lat: routeData.start_lat,
    start_lng: routeData.start_lng,
    start_location: routeData.start_location,
    target_distance_m: routeData.target_distance_m,
    is_loop: routeData.is_loop ?? false,
    routes_geojson: routeData.routes_geojson,
    route_count: routeData.route_count,
    name: routeData.name,
    notes: routeData.notes || '',
    tags: routeData.tags || [],
    is_favorite: routeData.is_favorite || false,
  }, authFetch);

  console.log('Creating saved route directly:', body);

  try {
    const response = authFetch
      ? await authFetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        })
      : await fetch(url, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      console.error('Backend error:', errorData);
      
      let errorMessage = 'Failed to save route';
      if (typeof errorData === 'object') {
        if (errorData.error) {
          errorMessage = errorData.error;
        } else if (errorData.name) {
          errorMessage = `Name error: ${errorData.name[0] || errorData.name}`;
        } else {
          errorMessage = JSON.stringify(errorData);
        }
      }
      
      throw new Error(errorMessage);
    }

    const result = await response.json();
    console.log('Route saved successfully:', result);
    return result;
  } catch (error) {
    console.error('Save route error:', error);
    throw error;
  }
}

/**
 * Get specific saved route
 * @param {number} id - Saved route ID
 * @param {Function} authFetch - Auth fetch function for authenticated users
 * @returns {Promise<Object>} Saved route
 */
export async function getSavedRouteById(id, authFetch) {
  const params = withSessionIdParam(authFetch);
  const url = `${API_BASE}/routes/saved/${id}/${params ? `?${params}` : ''}`;

  try {
    const response = authFetch
      ? await authFetch(url)
      : await fetch(url);

    if (!response.ok) {
      throw new Error(`Failed to fetch saved route: ${response.status}`);
    }

    return await response.json();
  } catch (error) {
    console.error('Get saved route by ID error:', error);
    throw error;
  }
}

/**
 * Update saved route
 * @param {number} id - Saved route ID
 * @param {Object} updates - Fields to update (name, notes, tags, is_favorite)
 * @param {Function} authFetch - Auth fetch function for authenticated users
 * @returns {Promise<Object>} Updated saved route
 */
export async function updateSavedRoute(id, updates, authFetch) {
  const params = withSessionIdParam(authFetch);
  const url = `${API_BASE}/routes/saved/${id}/${params ? `?${params}` : ''}`;

  try {
    const response = authFetch
      ? await authFetch(url, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(updates),
        })
      : await fetch(url, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(updates),
        });

    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.error || 'Failed to update saved route');
    }

    return await response.json();
  } catch (error) {
    console.error('Update saved route error:', error);
    throw error;
  }
}

/**
 * Delete saved route
 * @param {number} id - Saved route ID
 * @param {Function} authFetch - Auth fetch function for authenticated users
 * @returns {Promise<void>}
 */
export async function deleteSavedRoute(id, authFetch) {
  const params = withSessionIdParam(authFetch);
  const url = `${API_BASE}/routes/saved/${id}/${params ? `?${params}` : ''}`;

  try {
    const response = authFetch
      ? await authFetch(url, { method: 'DELETE' })
      : await fetch(url, { method: 'DELETE' });

    if (!response.ok) {
      throw new Error(`Failed to delete saved route: ${response.status}`);
    }
  } catch (error) {
    console.error('Delete saved route error:', error);
    throw error;
  }
}

/**
 * Clear all saved routes
 * @param {Function} authFetch - Auth fetch function for authenticated users
 * @returns {Promise<Object>} Result with deleted count
 */
export async function clearSavedRoutes(authFetch) {
  const params = withSessionIdParam(authFetch);
  const url = `${API_BASE}/routes/saved/clear/${params ? `?${params}` : ''}`;

  try {
    const response = authFetch
      ? await authFetch(url, { method: 'DELETE' })
      : await fetch(url, { method: 'DELETE' });

    if (!response.ok) {
      throw new Error(`Failed to clear saved routes: ${response.status}`);
    }

    return await response.json();
  } catch (error) {
    console.error('Clear saved routes error:', error);
    throw error;
  }
}

/**
 * Format timestamp for display
 * @param {string} timestamp - ISO timestamp
 * @returns {string} Formatted timestamp
 */
export function formatTimestamp(timestamp) {
  const date = new Date(timestamp);
  const now = new Date();
  const diff = now - date;
  
  // Less than 1 minute
  if (diff < 60000) {
    return 'Just now';
  }
  
  // Less than 1 hour
  if (diff < 3600000) {
    const minutes = Math.floor(diff / 60000);
    return `${minutes} minute${minutes !== 1 ? 's' : ''} ago`;
  }
  
  // Less than 24 hours
  if (diff < 86400000) {
    const hours = Math.floor(diff / 3600000);
    return `${hours} hour${hours !== 1 ? 's' : ''} ago`;
  }
  
  // Less than 7 days
  if (diff < 604800000) {
    const days = Math.floor(diff / 86400000);
    return `${days} day${days !== 1 ? 's' : ''} ago`;
  }
  
  // Format as date
  return date.toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: date.getFullYear() !== now.getFullYear() ? 'numeric' : undefined,
  });
}