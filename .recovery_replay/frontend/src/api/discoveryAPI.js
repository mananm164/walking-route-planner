/**
 * discoveryAPI.js
 * API client for Discovery features
 */

/**
 * Search for discovery routes using natural language
 */
export async function discoverRoutes({ query, lat, lon, time_min = 60, k = 3, seen_poi_ids, route_type, include_multi_poi}) {
  const response = await fetch(`/api/routes/discover/`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      query,
      lat,
      lon,
      time_min,
      k,
      enrich_pois: true,
      seen_poi_ids,
      route_type,
      include_multi_poi,
    }),
  });

  if (!response.ok) {
    const error = await response.json();
    throw new Error(error.error || 'Discovery failed');
  }

  return response.json();
}

/**
 * Get available theme routes
 */
export async function getThemes() {
  const response = await fetch(`/api/routes/themes/`);

  if (!response.ok) {
    throw new Error('Failed to fetch themes');
  }

  return response.json();
}

/**
 * Generate a themed route
 */
export async function generateThemeRoute({ theme, lat, lon, time_min = 60 }) {
  const response = await fetch(`/api/routes/themes/`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      theme,
      lat,
      lon,
      time_min,
    }),
  });

  if (!response.ok) {
    const error = await response.json();
    throw new Error(error.error || 'Theme route generation failed');
  }

  return response.json();
}

/**
 * Search for POIs
 */
export async function searchPOIs({ query, lat, lon, limit = 20 }) {
  const response = await fetch(`/api/pois/search/`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      query,
      lat,
      lon,
      limit,
    }),
  });

  if (!response.ok) {
    const error = await response.json();
    throw new Error(error.error || 'POI search failed');
  }

  return response.json();
}