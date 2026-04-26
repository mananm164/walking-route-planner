/**
 * Route History Panel Component
 */

import React, { useState, useEffect, useCallback } from 'react';
import { useAuth } from '../context/AuthContext';
import {
  getRouteHistory,
  getSavedRoutes,
  deleteRouteFromHistory,
  deleteSavedRoute,
  clearRouteHistory,
  clearSavedRoutes,
  saveRouteFromHistory,
  updateSavedRoute,
  formatTimestamp,
} from '../api/routeHistoryAPI';
import '../styles/RouteHistoryPanel.css';

export default function RouteHistoryPanel({ onRouteSelect, onClose }) {
  const { isAuthenticated, authFetch } = useAuth();
  
  const [activeTab, setActiveTab] = useState('history');
  const [history, setHistory] = useState([]);
  const [saved, setSaved] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  
  // Save dialog state
  const [showSaveDialog, setShowSaveDialog] = useState(false);
  const [routeToSave, setRouteToSave] = useState(null);
  const [saveName, setSaveName] = useState('');
  const [saveTags, setSaveTags] = useState('');
  const [isFavorite, setIsFavorite] = useState(false);

  /**
   * Load data from API
   */
  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);

    try {
      // Load history
      const historyData = await getRouteHistory({
        limit: 50,
        authFetch: isAuthenticated ? authFetch : null,
      });
      setHistory(historyData);

      // Load saved routes
      const savedData = await getSavedRoutes({
        authFetch: isAuthenticated ? authFetch : null,
      });
      setSaved(savedData);
    } catch (err) {
      console.error('Failed to load route data:', err);
      setError('Failed to load routes. Please try again.');
    } finally {
      setLoading(false);
    }
  }, [isAuthenticated, authFetch]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  /**
   * Handle route selection
   */
  const handleSelectRoute = (route) => {
    // Transform API response to match expected format
    const transformedRoute = {
      id: route.id,
      geojson: route.routes_geojson,
      metadata: {
        start_location: route.start_location,
        target_distance_m: route.target_distance_m,
        is_loop: route.is_loop,
        route_count: route.route_count,
        time_min: route.time_min,
        near_poi_kind: route.near_poi_kind,
      },
      timestamp: route.created_at,
      name: route.name, // For saved routes
    };
    
    onRouteSelect(transformedRoute);
  };

  /**
   * Delete history entry
   */
  const handleDeleteHistory = async (id, event) => {
    event.stopPropagation();
    
    if (!window.confirm('Delete this route from history?')) return;

    try {
      await deleteRouteFromHistory(id, isAuthenticated ? authFetch : null);
      await loadData();
    } catch (err) {
      console.error('Failed to delete history:', err);
      alert('Failed to delete route. Please try again.');
    }
  };

  /**
   * Delete saved route
   */
  const handleDeleteSaved = async (id, event) => {
    event.stopPropagation();
    
    if (!window.confirm('Delete this saved route?')) return;

    try {
      await deleteSavedRoute(id, isAuthenticated ? authFetch : null);
      await loadData();
    } catch (err) {
      console.error('Failed to delete saved route:', err);
      alert('Failed to delete route. Please try again.');
    }
  };

  /**
   * Clear all history
   */
  const handleClearAllHistory = async () => {
    if (!window.confirm('Clear all route history? This cannot be undone.')) return;

    try {
      await clearRouteHistory(isAuthenticated ? authFetch : null);
      await loadData();
    } catch (err) {
      console.error('Failed to clear history:', err);
      alert('Failed to clear history. Please try again.');
    }
  };

  /**
   * Clear all saved routes
   */
  const handleClearAllSaved = async () => {
    if (!window.confirm('Delete all saved routes? This cannot be undone.')) return;

    try {
      await clearSavedRoutes(isAuthenticated ? authFetch : null);
      await loadData();
    } catch (err) {
      console.error('Failed to clear saved routes:', err);
      alert('Failed to clear saved routes. Please try again.');
    }
  };

  /**
   * Open save dialog
   */
  const handleSaveClick = (route, event) => {
    event.stopPropagation();
    
    // Extract short location name (just first part before comma)
    const locationName = route.start_location || 'Unknown';
    const shortLocation = locationName.split(',')[0].trim(); // Gets "Milk & Honey" instead of full address
    
    setRouteToSave(route);
    setSaveName(`Route from ${shortLocation}`.substring(0, 100)); // Limit to 100 chars
    setSaveTags('');
    setIsFavorite(false);
    setShowSaveDialog(true);
  };

  /**
   * Confirm save
   */
  const handleConfirmSave = async () => {
    if (!routeToSave || !saveName.trim()) return;

    try {
      const tags = saveTags
        .split(',')
        .map(t => t.trim())
        .filter(t => t.length > 0);

      await saveRouteFromHistory(
        routeToSave.id,
        saveName.trim(),
        {
          tags,
          isFavorite,
          authFetch: isAuthenticated ? authFetch : null,
        }
      );

      setShowSaveDialog(false);
      setRouteToSave(null);
      setSaveName('');
      setSaveTags('');
      setIsFavorite(false);
      
      await loadData();
      setActiveTab('saved'); // Switch to saved tab
    } catch (err) {
      console.error('Failed to save route:', err);
      alert(err.message || 'Failed to save route. Please try again.');
    }
  };

  /**
   * Toggle favorite status
   */
  const handleToggleFavorite = async (route, event) => {
    event.stopPropagation();

    try {
      await updateSavedRoute(
        route.id,
        { is_favorite: !route.is_favorite },
        isAuthenticated ? authFetch : null
      );
      await loadData();
    } catch (err) {
      console.error('Failed to toggle favorite:', err);
      alert('Failed to update favorite status.');
    }
  };

  const currentRoutes = activeTab === 'history' ? history : saved;
  const count = currentRoutes.length;

  return (
    <div className="route-history-panel">
      {/* Header */}
      <div className="history-header">
        <div className="history-header-content">
          <span className="history-icon">{activeTab === 'history' ? '🕒' : '⭐'}</span>
          <div>
            <h3 className="history-title">
              {activeTab === 'history' ? 'Route History' : 'Saved Routes'}
            </h3>
            <p className="history-subtitle">
              {loading ? 'Loading...' : `${count} route${count !== 1 ? 's' : ''}`}
            </p>
          </div>
        </div>
        <button className="history-close-btn" onClick={onClose} title="Close">
          ✕
        </button>
      </div>

      {/* Tabs */}
      <div className="history-tabs">
        <button
          className={`history-tab ${activeTab === 'history' ? 'active' : ''}`}
          onClick={() => setActiveTab('history')}
        >
          <span className="tab-icon">🕒</span>
          <span className="tab-label">History</span>
          <span className="tab-badge">{history.length}</span>
        </button>
        <button
          className={`history-tab ${activeTab === 'saved' ? 'active' : ''}`}
          onClick={() => setActiveTab('saved')}
        >
          <span className="tab-icon">⭐</span>
          <span className="tab-label">Saved</span>
          <span className="tab-badge">{saved.length}</span>
        </button>
      </div>

      {/* Content */}
      <div className="history-content">
        {error && (
          <div className="history-error">
            <span className="error-icon">⚠️</span>
            <span>{error}</span>
            <button onClick={loadData} className="retry-btn">Retry</button>
          </div>
        )}

        {loading && !error && (
          <div className="history-loading">
            <div className="loading-spinner"></div>
            <p>Loading routes...</p>
          </div>
        )}

        {!loading && !error && count === 0 && (
          <div className="history-empty">
            <p className="empty-icon">{activeTab === 'history' ? '📍' : '⭐'}</p>
            <p className="empty-text">
              {activeTab === 'history' 
                ? 'No route history yet' 
                : 'No saved routes yet'}
            </p>
            <p className="empty-hint">
              {activeTab === 'history'
                ? 'Generate routes to see them here'
                : 'Save your favorite routes from history'}
            </p>
          </div>
        )}

        {!loading && !error && count > 0 && (
          <>
            <div className="history-list">
              {currentRoutes.map((route) => {
                const routeCount = route.route_count || 0;
                const targetDist = route.target_distance_m || 0;
                const distKm = (targetDist / 1000).toFixed(1);
                const isLoop = route.is_loop;
                const isSaved = activeTab === 'saved';

                return (
                  <div
                    key={route.id}
                    className="history-item"
                    onClick={() => handleSelectRoute(route)}
                  >
                    <div className="history-item-icon">
                      {isLoop ? '🔄' : '➡️'}
                    </div>
                    
                    <div className="history-item-content">
                      <div className="history-item-title">
                        {isSaved && route.name 
                          ? route.name 
                          : route.start_location || 'Unknown Location'}
                      </div>
                      
                      {isSaved && route.tags && route.tags.length > 0 && (
                        <div className="history-item-tags">
                          {route.tags.map((tag, idx) => (
                            <span key={idx} className="tag">{tag}</span>
                          ))}
                        </div>
                      )}
                      
                      <div className="history-item-meta">
                        <span className="meta-item">
                          📍 {distKm} km
                        </span>
                        <span className="meta-item">
                          🗺️ {routeCount} route{routeCount !== 1 ? 's' : ''}
                        </span>
                        <span className="meta-item">
                          {isLoop ? '🔄 Loop' : '➡️ One-way'}
                        </span>
                      </div>
                      
                      <div className="history-item-time">
                        {formatTimestamp(route.created_at)}
                      </div>
                    </div>

                    <div className="history-item-actions">
                      {isSaved && (
                        <button
                          className={`history-favorite-btn ${route.is_favorite ? 'active' : ''}`}
                          onClick={(e) => handleToggleFavorite(route, e)}
                          title={route.is_favorite ? 'Remove from favorites' : 'Add to favorites'}
                        >
                          {route.is_favorite ? '⭐' : '☆'}
                        </button>
                      )}
                      
                      {!isSaved && (
                        <button
                          className="history-save-btn"
                          onClick={(e) => handleSaveClick(route, e)}
                          title="Save route"
                        >
                          ⭐
                        </button>
                      )}
                      
                      <button
                        className="history-delete-btn"
                        onClick={(e) => isSaved ? handleDeleteSaved(route.id, e) : handleDeleteHistory(route.id, e)}
                        title="Delete"
                      >
                        🗑️
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Footer */}
            <div className="history-footer">
              <button 
                className="clear-all-btn" 
                onClick={activeTab === 'history' ? handleClearAllHistory : handleClearAllSaved}
              >
                {activeTab === 'history' ? 'Clear All History' : 'Delete All Saved'}
              </button>
            </div>
          </>
        )}
      </div>

      {/* Save Dialog */}
      {showSaveDialog && (
        <div className="save-dialog-overlay" onClick={() => setShowSaveDialog(false)}>
          <div className="save-dialog" onClick={(e) => e.stopPropagation()}>
            <div className="save-dialog-header">
              <h3>Save Route</h3>
              <button onClick={() => setShowSaveDialog(false)}>✕</button>
            </div>
            
            <div className="save-dialog-body">
              <div className="dialog-form-group">
                <label className="dialog-label">Route Name *</label>
                <input
                  type="text"
                  className="dialog-input"
                  value={saveName}
                  onChange={(e) => setSaveName(e.target.value)}
                  placeholder="Enter a name for this route"
                  maxLength={100}
                  autoFocus
                />
              </div>

              <div className="dialog-form-group">
                <label className="dialog-label">Tags (optional)</label>
                <input
                  type="text"
                  className="dialog-input"
                  value={saveTags}
                  onChange={(e) => setSaveTags(e.target.value)}
                  placeholder="e.g. pub, evening, scenic (comma-separated)"
                />
                <span className="dialog-hint">Separate tags with commas</span>
              </div>

              <div className="dialog-form-group">
                <label className="dialog-checkbox">
                  <input
                    type="checkbox"
                    checked={isFavorite}
                    onChange={(e) => setIsFavorite(e.target.checked)}
                  />
                  <span>Mark as favorite ⭐</span>
                </label>
              </div>
            </div>
            
            <div className="save-dialog-footer">
              <button 
                className="save-dialog-cancel"
                onClick={() => setShowSaveDialog(false)}
              >
                Cancel
              </button>
              <button 
                className="save-dialog-confirm"
                onClick={handleConfirmSave}
                disabled={!saveName.trim()}
              >
                Save Route
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}