/**
 * TransitLayer Component
 * Manages and displays transit stops on the map
 */

import React, { useEffect, useState, useCallback } from 'react';
import { useMap } from 'react-leaflet';
import TransitMarker from './TransitMarker';
import { fetchStopsInBounds } from '../api/transitAPI';
import { debounce, isStopVisible } from '../utils/transitUtils';

export default function TransitLayer({ 
  enabled, 
  filters, 
  onStopClick
}) {
  const map = useMap();
  const [stops, setStops] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  /**
   * Fetch stops for current map bounds
   */
  const fetchStops = useCallback(async () => {
    if (!enabled) {
      setStops([]);
      return;
    }

    try {
      setLoading(true);
      setError(null);

      // Get map bounds
      const bounds = map.getBounds();
      
      // Check if bounds are valid
      if (!bounds || !bounds.isValid()) {
        console.warn('Map bounds not ready yet');
        setLoading(false);
        return;
      }

      const boundsData = {
        minLon: bounds.getWest(),
        minLat: bounds.getSouth(),
        maxLon: bounds.getEast(),
        maxLat: bounds.getNorth(),
      };

      // Determine which stop types to fetch based on filters
      let stopType = null;
      const activeTypes = [];
      if (filters.showBus) activeTypes.push('bus');
      if (filters.showTram) activeTypes.push('tram');
      if (filters.showTrain) activeTypes.push('train');

      // If only one type is active, filter on backend
      // If multiple or none, fetch all and filter on frontend
      if (activeTypes.length === 1) {
        stopType = activeTypes[0];
      }

      const data = await fetchStopsInBounds(boundsData, stopType, 500);
      
      if (data && data.features) {
        setStops(data.features);
      }
    } catch (err) {
      console.error('Error fetching transit stops:', err);
      setError('Failed to load transit stops');
    } finally {
      setLoading(false);
    }
  }, [map, enabled, filters]);

  /**
   * Debounced fetch to avoid excessive API calls during pan/zoom
   */
  const debouncedFetch = useCallback(
    debounce(fetchStops, 500),
    [fetchStops]
  );

  /**
   * Fetch stops on mount and when filters change
   */
  useEffect(() => {
    if (!enabled) return;
    
    // Add a small delay to ensure map is ready
    const timer = setTimeout(() => {
      if (map && map.getBounds()) {
        fetchStops();
      }
    }, 500);
    
    return () => clearTimeout(timer);
  }, [enabled, filters, map, fetchStops]);

  /**
   * Fetch stops when map moves or zooms
   */
  useEffect(() => {
    if (!enabled || !map) return;

    const handleMoveEnd = () => {
      if (map.getBounds() && map.getBounds().isValid()) {
        debouncedFetch();
      }
    };

    map.on('moveend', handleMoveEnd);
    map.on('zoomend', handleMoveEnd);

    return () => {
      map.off('moveend', handleMoveEnd);
      map.off('zoomend', handleMoveEnd);
    };
  }, [map, enabled, debouncedFetch]);

  /**
   * Filter stops based on current filters
   */
  const visibleStops = stops.filter(stop => isStopVisible(stop, filters));

  /**
   * Don't render markers if layer is disabled
   */
  if (!enabled) {
    return null;
  }

  return (
    <>
      {visibleStops.map((stop) => (
        <TransitMarker
          key={stop.properties.stop_id}
          stop={stop}
          onStopClick={onStopClick}
        />
      ))}
      
      {loading && (
        <div className="transit-loading">
          Loading transit stops...
        </div>
      )}
      
      {error && (
        <div className="transit-error">
          {error}
        </div>
      )}
    </>
  );
}