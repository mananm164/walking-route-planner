/**
 * RoutesList.jsx - Bottom Sheet Style with Save & Directions
 */

import React, { useState } from 'react';
import RouteCard from './RouteCard';
import SaveRouteDialog from './SaveRouteDialog';
import RouteDirectionsAdapter from './RouteDirectionsAdapter';
import Notification from './Notification';
import { createSavedRoute } from '../api/routeHistoryAPI';
import { useAuth } from '../context/AuthContext';
import '../styles/RoutesBottomSheet.css';

export default function RoutesList({ 
  routes, 
  selectedRouteIndex, 
  onRouteSelect, 
  onClose, 
  startLocation, 
  onDirectionsAccessed 
}) {
  const { isAuthenticated, authFetch } = useAuth();
  const [expanded, setExpanded] = useState(false);
  const [showSaveDialog, setShowSaveDialog] = useState(false);
  const [routeToSave, setRouteToSave] = useState(null);
  const [showDirections, setShowDirections] = useState(false);
  const [selectedRouteForDirections, setSelectedRouteForDirections] = useState(null);
  const [toast, setToast] = useState(null);

  if (!routes?.features?.length) return null;

  const handleSaveClick = (route, index, event) => {
    event.stopPropagation();
    
    // Extract short location name
    const locationName = startLocation?.label || 'Unknown';
    const shortLocation = locationName.split(',')[0].trim();
    const defaultName = `Route from ${shortLocation}`.substring(0, 100);
    
    setRouteToSave({ route, index, defaultName });
    setShowSaveDialog(true);
  };

  const handleSaveRoute = async (saveData) => {
    if (!routeToSave) return;

    const { route } = routeToSave;
    
    try {
      const singleRouteGeojson = {
        type: 'FeatureCollection',
        features: [route],
      };

      const startName = startLocation?.label || 'Start Point';

      await createSavedRoute({
        start_location: startName,
        target_distance_m: route.properties.length_m,
        is_loop: route.properties.route_type === 'loop',
        routes_geojson: singleRouteGeojson,
        route_count: 1,
        name: saveData.name,
        notes: saveData.notes,
        tags: saveData.tags,
        is_favorite: saveData.isFavorite,
      }, isAuthenticated ? authFetch : null);

      setShowSaveDialog(false);
      setRouteToSave(null);
      
      // Show success toast
      setToast({
        message: `Route "${saveData.name}" saved successfully!`,
        type: 'success',
      });
    } catch (error) {
      console.error('Failed to save route:', error);
      
      // Show error toast
      setToast({
        message: error.message || 'Failed to save route. Please try again.',
        type: 'error',
      });
    }
  };

  const handleDirectionsClick = (route, index, event) => {
    event.stopPropagation();
    setSelectedRouteForDirections({ route, index });
    setShowDirections(true);
    
    if (onDirectionsAccessed) {
      onDirectionsAccessed(route, index);
    }
  };

  return (
    <>
      {/* Bottom Sheet */}
      <div className={`routes-bottom-sheet ${expanded ? 'expanded' : ''}`}>
        {/* Drag Handle */}
        <div className="bottom-sheet-handle" onClick={() => setExpanded(!expanded)}>
          <div className="handle-bar"></div>
        </div>

        {/* Header */}
        <div className="bottom-sheet-header">
          <div className="header-left">
            <span className="header-icon">🗺️</span>
            <div className="header-text">
              <h3 className="header-title">Suggested Routes</h3>
              <p className="header-subtitle">{routes.features.length} options</p>
            </div>
          </div>
          <button className="close-btn" onClick={onClose}>✕</button>
        </div>

        {/* Routes Container */}
        <div className="routes-container">
          <div className="routes-list">
            {routes.features.map((route, index) => (
              <div key={index} style={{ marginBottom: '12px' }}>
                <RouteCard
                  route={route}
                  index={index}
                  isSelected={selectedRouteIndex === index}
                  onClick={() => onRouteSelect(index)}
                  startLocation={startLocation}
                />
                
                {/* Action Buttons */}
                <div style={{
                  display: 'flex',
                  gap: '8px',
                  marginTop: '8px',
                  padding: '0 12px',
                }}>
                  <button
                    onClick={(e) => handleDirectionsClick(route, index, e)}
                    style={{
                      flex: 1,
                      padding: '10px 16px',
                      borderRadius: '10px',
                      border: '2px solid #3b82f6',
                      background: 'white',
                      color: '#3b82f6',
                      fontSize: '14px',
                      fontWeight: '600',
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: '6px',
                      transition: 'all 0.2s',
                    }}
                    onMouseEnter={(e) => {
                      e.currentTarget.style.background = '#3b82f6';
                      e.currentTarget.style.color = 'white';
                      e.currentTarget.style.transform = 'translateY(-2px)';
                      e.currentTarget.style.boxShadow = '0 4px 12px rgba(59, 130, 246, 0.3)';
                    }}
                    onMouseLeave={(e) => {
                      e.currentTarget.style.background = 'white';
                      e.currentTarget.style.color = '#3b82f6';
                      e.currentTarget.style.transform = 'translateY(0)';
                      e.currentTarget.style.boxShadow = 'none';
                    }}
                  >
                    <span>🧭</span>
                    <span>Directions</span>
                  </button>
                  
                  <button
                    onClick={(e) => handleSaveClick(route, index, e)}
                    style={{
                      flex: 1,
                      padding: '10px 16px',
                      borderRadius: '10px',
                      border: '2px solid #fbbf24',
                      background: 'white',
                      color: '#f59e0b',
                      fontSize: '14px',
                      fontWeight: '600',
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      gap: '6px',
                      transition: 'all 0.2s',
                    }}
                    onMouseEnter={(e) => {
                      e.currentTarget.style.background = 'linear-gradient(135deg, #fbbf24 0%, #f59e0b 100%)';
                      e.currentTarget.style.color = 'white';
                      e.currentTarget.style.transform = 'translateY(-2px)';
                      e.currentTarget.style.boxShadow = '0 4px 12px rgba(251, 191, 36, 0.3)';
                    }}
                    onMouseLeave={(e) => {
                      e.currentTarget.style.background = 'white';
                      e.currentTarget.style.color = '#f59e0b';
                      e.currentTarget.style.transform = 'translateY(0)';
                      e.currentTarget.style.boxShadow = 'none';
                    }}
                  >
                    <span>⭐</span>
                    <span>Save</span>
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Expand Hint */}
        {!expanded && (
          <div className="expand-hint">
            <span className="hint-icon">↑</span>
            <span>Tap to see all routes</span>
          </div>
        )}
      </div>

      {/* Save Dialog */}
      {showSaveDialog && routeToSave && (
        <SaveRouteDialog
          route={routeToSave.route}
          onSave={handleSaveRoute}
          onCancel={() => {
            setShowSaveDialog(false);
            setRouteToSave(null);
          }}
        />
      )}

      {/* Directions Panel */}
      {showDirections && selectedRouteForDirections && (
        <RouteDirectionsAdapter
          route={selectedRouteForDirections.route}
          routeIndex={selectedRouteForDirections.index}
          startLocation={startLocation}
          onClose={() => {
            setShowDirections(false);
            setSelectedRouteForDirections(null);
          }}
        />
      )}

      {/* Toast Notification */}
      {toast && (
        <Notification
          message={toast.message}
          type={toast.type}
          onClose={() => setToast(null)}
        />
      )}
    </>
  );
}