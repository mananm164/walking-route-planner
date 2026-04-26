/**
 * Transit API Client
 */

const API_BASE_URL = 'http://localhost:8000/api/transit';

/**
 * Fetch transit stops within a bounding box
 * @param {Object} bounds - Map bounds {minLon, minLat, maxLon, maxLat}
 * @param {string} type - Stop type filter ('bus', 'tram', 'train', or null)
 * @param {number} limit - Maximum number of stops to return
 * @returns {Promise<Object>} GeoJSON FeatureCollection
 */

export async function fetchStopsInBounds(bounds, type = null, limit = 100) {
    try{
        const {minLat, minLon, maxLat, maxLon} = bounds;
        const bbox = `${minLon},${minLat},${maxLon},${maxLat}`;
    
        let url = `${API_BASE_URL}/stops/?bbox=${bbox}&limit=${limit}`;
        if (type) {
        url += `&type=${type}`;
        }

        const response = await fetch(url);
        if(!response.ok){
            throw new Error(`HTTP error! status: ${response.status}`);
        }

        const data = await response.json();
        return data;
    } catch (error){
        console.log("Error fetching stops in bounds" , error);
        throw error;
    }
}

/**
 * Fetch transit stops near a location
 * @param {number} lat - Latitude
 * @param {number} lon - Longitude
 * @param {number} radiusM - Radius in meters
 * @param {string} type - Stop type filter
 * @param {number} limit - Maximum number of stops
 * @returns {Promise<Object>} GeoJSON FeatureCollection
 */

export async function fetchNearbyStops(lat, lon, radius_m = 500, type = null, limit = 50){
    try{
        let url = `${API_BASE_URL}/stops/nearby/?lat=${lat}&lon=${lon}&radius_m=${radius_m}&limit=${limit}`;
        if (type) {
            url += `&type=${type}`;
        }

        const response = await fetch(url);
        if(!response.ok){
            throw new Error(`HTTP error! status: ${response.status}`);
        }

        const data = await response.json()
        return data;
    } catch (error){
        console.log("Error while fetching nearby stops" , error);
        throw error;
    }
}

/**
 * Fetch next departures from a stop
 * @param {string} stopId - Stop ID
 * @param {number} count - Number of departures to fetch
 * @returns {Promise<Object>} Stop info and departures array
 */
export async function fetchNextDepartures(stopId, count = 10) {
  try {
        const url = `${API_BASE_URL}/stops/${stopId}/next/?count=${count}`;
        
        const response = await fetch(url);
        if(!response.ok){
            throw new Error(`HTML Error! status: ${response.status}`);
        }

        const data = await response.json();
        return data;
  } catch (error){
        console.log("Error while fetching next departure" , error);
        throw error;
  }
}

/**
 * Fetch all transit routes
 * @param {string} type - Route type filter ('bus', 'tram', 'rail')
 * @returns {Promise<Array>} Array of route objects
 */
export async function fetchRoutes(type = null) {
    try {
        let url = `${API_BASE_URL}/routes/`;
        if (type) {
        url += `?type=${type}`;
        }

        const response = await fetch(url);
        if(!response.ok){
            throw new error(`HTTP error! status: ${response.status}`);
        }

        const data = await response.json();
        return data;
    } catch(error) { 
        console.error('Error while fetching routes:' , error);
        throw error;
    } 
}

/**
 * Fetch stops along a route
 * @param {Array} coordinates - Array of [lon, lat] coordinates
 * @param {number} bufferM - Buffer distance in meters
 * @param {Array} stopTypes - Array of stop types to include
 * @returns {Promise<Array>} Array of stops along the route
 */
export async function fetchStopsAlongRoute(coordinates, bufferM = 200, stopTypes = ['bus', 'tram', 'train']) {
  try {
        const url = `${API_BASE_URL}/stops-along-route/`;
        
        const response = await fetch(url, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
        },
        body: JSON.stringify({
            coordinates,
            buffer_m: bufferM,
            stop_types: stopTypes,
        }),
        });
        
        if (!response.ok) {
        throw new Error(`HTTP error! status: ${response.status}`);
        }
        
        const data = await response.json();
        return data;
    } catch (error) {
        console.error('Error fetching stops along route:', error);
        throw error;
    }
}

/**
 * Fetch a multi-modal route (walk + transit + walk) between two coordinates.
 *
 * @param {Object} params
 * @param {number} params.fromLat - Origin latitude
 * @param {number} params.fromLon - Origin longitude
 * @param {number} params.toLat - Destination latitude
 * @param {number} params.toLon - Destination longitude
 * @param {string} [params.departTime] - Departure time as "HH:MM" or "HH:MM:SS", defaults to now
 * @param {number} [params.maxWalkM=600] - Max walking distance to/from stop in metres
 * @param {number} [params.maxTransfers=3] - Max number of transit transfers
 * @param {Array}  [params.modes] - e.g. ['bus','tram'] — omit for all modes
 *
 * @returns {Promise<Object>} { routes: [...], meta: {...} }
 */
export async function fetchMultimodalRoute({
    fromLat,
    fromLon,
    toLat,
    toLon,
    departTime = null,
    maxWalkM = 500,
    maxTransfers = 2,
    modes = null,
}){
    try{
        const url = `${API_BASE_URL}/multimodal/`;

        const body = {
            from_lat: fromLat,
            from_lon: fromLon,
            to_lat: toLat,
            to_lon: toLon,
            max_walk_m: maxWalkM,
            max_transfers: maxTransfers,
        };

        if(departTime){
            body.depart_time = departTime;
        }

        if(modes && modes.length > 0){
            body.modes = modes;
        }

        const response = await fetch(url, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
            },
            body: JSON.stringify(body),
        });

        if(!response.ok){
            // Return empty result rather than throwing on 404 (no route found)
            if(response.status == 404){
                return {routes : [], meta : {routes_found: 0}};
            }
            throw new Error(`HTTP error! status: ${response.status}`);
        }

        const data = await response.json();
        return data;
    } catch (error){
        console.error('Error fetching multimodal route', error);
        throw error;
    }
} 


