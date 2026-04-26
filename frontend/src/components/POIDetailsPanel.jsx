// frontend/src/components/POIDetailsPanel.jsx

import React, { useState } from 'react';
import {
  X, MapPin, Star, Phone, Globe, Clock,
  Navigation, Map, AlertCircle, Crosshair,
} from 'lucide-react';
import DirectionsPanel from './DirectionsPanel';
import { getPOIDirections } from '../api/directionsAPI';
import '../styles/POIDetailsPanel.css';

export default function POIDetailsPanel({ poi, onClose, userLocation }) {
  const [showDirections,    setShowDirections]    = useState(false);
  const [directionsRoute,   setDirectionsRoute]   = useState(null);
  const [loadingDirections, setLoadingDirections] = useState(false);
  const [directionsError,   setDirectionsError]   = useState(null);

  if (!poi) return null;

  const props  = poi.properties || {};
  const coords = poi.geometry?.coordinates || [];
  const [lng, lat] = coords;

  const handleGetDirections = async () => {
    if (!userLocation?.lat || !userLocation?.lng) {
      alert('Please enable location services to get directions');
      return;
    }
    setLoadingDirections(true);
    setDirectionsError(null);
    try {
      const route = await getPOIDirections(
        { lat: userLocation.lat, lng: userLocation.lng, name: userLocation.name || 'Your Location' },
        props.id,
      );
      setDirectionsRoute(route);
      setShowDirections(true);
    } catch (error) {
      console.error('Failed to get directions:', error);
      setDirectionsError(error.message || 'Could not calculate directions');
      setTimeout(() => {
        if (window.confirm('Could not calculate walking directions. Open Google Maps instead?')) {
          openInGoogleMaps();
        }
      }, 100);
    } finally {
      setLoadingDirections(false);
    }
  };

  const openInGoogleMaps = () => {
    if (!lat || !lng) return;
    window.open(`https://www.google.com/maps/search/?api=1&query=${lat},${lng}`, '_blank', 'noopener,noreferrer');
  };

  const formatDistance = (m) => {
    if (!m) return '';
    return m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(1)} km`;
  };

  return (
    <>
      <div className="poi-details-panel">
        {/*  Header  */}
        <div className="poi-header">
          <div className="poi-header-content">
            <div className="poi-category-icon">
              {getCategoryEmoji(props.category)}
            </div>
            <div className="poi-header-text">
              <h2 className="poi-name">{props.name || 'Unnamed Location'}</h2>
              <div className="poi-category">{props.category?.toUpperCase() || 'PLACE'}</div>
            </div>
          </div>
          <button className="close-btn" onClick={onClose} aria-label="Close">
            <X size={14} strokeWidth={2.5} />
          </button>
        </div>

        {/*  Info rows  */}
        <div className="poi-info">
          {props.distance_m && (
            <div className="poi-info-item">
              <span className="info-icon"><MapPin size={15} /></span>
              <span className="info-text">{formatDistance(props.distance_m)} away</span>
            </div>
          )}

          {props.rating && (
            <div className="poi-info-item">
              <span className="info-icon"><Star size={15} /></span>
              <span className="info-text">
                {props.rating.toFixed(1)}
                {props.rating_count && ` (${props.rating_count} reviews)`}
              </span>
            </div>
          )}

          {props.address && (
            <div className="poi-info-item">
              <span className="info-icon"><MapPin size={15} /></span>
              <span className="info-text">{props.address}</span>
            </div>
          )}

          {props.phone && (
            <div className="poi-info-item">
              <span className="info-icon"><Phone size={15} /></span>
              <a href={`tel:${props.phone}`} className="info-link">{props.phone}</a>
            </div>
          )}

          {props.website && (
            <div className="poi-info-item">
              <span className="info-icon"><Globe size={15} /></span>
              <a href={props.website} target="_blank" rel="noopener noreferrer" className="info-link">
                Visit Website
              </a>
            </div>
          )}

          {props.opening_hours_raw && (
            <div className="poi-info-item">
              <span className="info-icon"><Clock size={15} /></span>
              <span className="info-text">{props.opening_hours_raw}</span>
            </div>
          )}

          {lat && lng && (
            <div className="poi-info-item">
              <span className="info-icon"><Crosshair size={15} /></span>
              <span className="info-coords">{lat.toFixed(5)}, {lng.toFixed(5)}</span>
            </div>
          )}
        </div>

        {/*  Actions  */}
        <div className="poi-actions">
          <button onClick={handleGetDirections} disabled={loadingDirections} className="action-btn primary">
            <Navigation size={15} />
            {loadingDirections ? 'Calculating…' : 'Get Directions'}
          </button>
          <button onClick={openInGoogleMaps} className="action-btn secondary">
            <Map size={15} /> Open in Maps
          </button>
        </div>

        {/*  Error  */}
        {directionsError && !showDirections && (
          <div className="directions-error">
            <AlertCircle size={14} />
            {directionsError}
          </div>
        )}
      </div>

      {showDirections && directionsRoute && (
        <DirectionsPanel
          route={directionsRoute}
          onClose={() => { setShowDirections(false); setDirectionsRoute(null); setDirectionsError(null); }}
          onStepClick={(step, index) => console.log('Navigation step clicked:', { step, index })}
        />
      )}
    </>
  );
}

/*  Category emoji helper  */
function getCategoryEmoji(category) {
  const map = {
    pub: '🍺', bar: '🍸', cafe: '☕', restaurant: '🍽️',
    park: '🌳', museum: '🏛️', shop: '🛍️', hotel: '🏨',
    cinema: '🎬', library: '📚', hospital: '🏥',
    pharmacy: '💊', bank: '🏦', atm: '💳', station: '🚉',
  };
  return map[category?.toLowerCase()] || '📍';
}
