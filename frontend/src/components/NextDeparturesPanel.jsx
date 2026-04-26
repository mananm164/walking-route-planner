/**
 * NextDeparturesPanel Component
 * Displays next departures from a selected transit stop
 */

import React, { useEffect, useState } from 'react';
import { fetchNextDepartures } from '../api/transitAPI';
import { 
  formatDepartureTime, 
  getRouteColor, 
  getContrastingColor,
  getStopIcon,
  groupDeparturesByRoute 
} from '../utils/transitUtils';

export default function NextDeparturesPanel({ stop, onClose }) {
  const [departures, setDepartures] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [lastUpdated, setLastUpdated] = useState(null);

  /**
   * Fetch departures for the selected stop
   */
  const loadDepartures = async () => {
    if (!stop) return;

    try {
      setLoading(true);
      setError(null);

      const stopId = stop.properties?.stop_id || stop.stop_id;
      const data = await fetchNextDepartures(stopId, 20);

      if (data && data.departures) {
        setDepartures(data.departures);
        setLastUpdated(new Date());
      } else {
        setDepartures([]);
      }
    } catch (err) {
      console.error('Error fetching departures:', err);
      setError('Failed to load departure times');
    } finally {
      setLoading(false);
    }
  };

  /**
   * Load departures on mount and set up auto-refresh
   */
  useEffect(() => {
    loadDepartures();

    // Refresh every 30 seconds
    const interval = setInterval(loadDepartures, 30000);

    return () => clearInterval(interval);
  }, [stop]);

  if (!stop) return null;

  const stopName = stop.properties?.stop_name || stop.stop_name;
  const stopType = stop.properties?.stop_type || stop.stop_type;

  return (
    <div className="next-departures-panel">
      {/* Header */}
      <div className="departures-header">
        <div className="departures-header-content">
          <span className="departures-icon">{getStopIcon(stopType)}</span>
          <div>
            <h3 className="departures-stop-name">{stopName}</h3>
            <p className="departures-stop-type">{stopType.toUpperCase()} STOP</p>
          </div>
        </div>
        <button className="departures-close" onClick={onClose}>
          ✕
        </button>
      </div>

      {/* Content */}
      <div className="departures-content">
        {loading && (
          <div className="departures-loading">
            <div className="spinner"></div>
            <p>Loading departures...</p>
          </div>
        )}

        {error && (
          <div className="departures-error">
            <p>{error}</p>
            <button onClick={loadDepartures}>Try Again</button>
          </div>
        )}

        {!loading && !error && departures.length === 0 && (
          <div className="departures-empty">
            <p>No upcoming departures in the next 2 hours</p>
          </div>
        )}

        {!loading && !error && departures.length > 0 && (
          <>
            <div className="departures-list">
              {departures.map((departure, index) => {
                const bgColor = getRouteColor(departure.route_color, stopType);
                const textColor = getContrastingColor(bgColor);

                return (
                  <div key={index} className="departure-item">
                    <div 
                      className="departure-route"
                      style={{ 
                        backgroundColor: bgColor,
                        color: textColor 
                      }}
                    >
                      {departure.route_short_name || departure.route_long_name}
                    </div>
                    
                    <div className="departure-details">
                      <div className="departure-headsign">
                        {departure.trip_headsign || departure.route_long_name}
                      </div>
                      <div className="departure-time">
                        {formatDepartureTime(departure.minutes_until, departure.departure_time)}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>

            {lastUpdated && (
              <div className="departures-footer">
                Last updated: {lastUpdated.toLocaleTimeString()}
                <button 
                  className="refresh-button"
                  onClick={loadDepartures}
                  disabled={loading}
                >
                   Refresh
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}