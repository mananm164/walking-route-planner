/**
 * SaveRouteDialog.jsx
 */

import React, { useState } from 'react';
import '../styles/SaveRouteDialog.css';

export default function SaveRouteDialog({ route, onSave, onCancel }) {
  const [name, setName] = useState('');
  const [tags, setTags] = useState('');
  const [isFavorite, setIsFavorite] = useState(false);
  const [notes, setNotes] = useState('');

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!name.trim()) return;

    const tagArray = tags
      .split(',')
      .map(t => t.trim())
      .filter(t => t.length > 0);

    onSave({
      name: name.trim(),
      tags: tagArray,
      isFavorite,
      notes: notes.trim(),
    });
  };

  // Get route stats for preview
  const lengthKm = ((route.properties?.length_m || 0) / 1000).toFixed(2);
  const timeMin = Math.round(route.properties?.estimated_time_min || route.properties?.duration_s / 60 || 0);
  const isLoop = route.properties?.route_type === 'loop';

  return (
    <div className="save-dialog-overlay" onClick={onCancel}>
      <div className="save-dialog-modern" onClick={(e) => e.stopPropagation()}>
        {/* Header */}
        <div className="save-dialog-header-modern">
          <div className="save-dialog-icon">⭐</div>
          <div>
            <h2 className="save-dialog-title-modern">Save this route</h2>
            <p className="save-dialog-subtitle">Add to your favorites for quick access</p>
          </div>
          <button className="save-dialog-close-modern" onClick={onCancel}>
            ✕
          </button>
        </div>

        {/* Route Preview */}
        <div className="route-preview-card">
          <div className="route-preview-icon">{isLoop ? '🔄' : '➡️'}</div>
          <div className="route-preview-stats">
            <div className="preview-stat">
              <span className="preview-stat-value">{lengthKm}</span>
              <span className="preview-stat-label">km</span>
            </div>
            <div className="preview-stat-divider">·</div>
            <div className="preview-stat">
              <span className="preview-stat-value">{timeMin}</span>
              <span className="preview-stat-label">min</span>
            </div>
            <div className="preview-stat-divider">·</div>
            <div className="preview-stat-badge">{isLoop ? 'Loop' : 'One-way'}</div>
          </div>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="save-dialog-form-modern">
          {/* Route Name */}
          <div className="form-group-modern">
            <label className="form-label-modern">
              <span className="form-label-text">Route name</span>
              <span className="form-label-required">*</span>
            </label>
            <input
              type="text"
              className="form-input-modern"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g., Morning coffee walk, Evening pub route"
              maxLength={100}
              autoFocus
              required
            />
            <div className="form-hint">{name.length}/100 characters</div>
          </div>

          {/* Tags */}
          <div className="form-group-modern">
            <label className="form-label-modern">
              <span className="form-label-text">Tags</span>
              <span className="form-label-optional">(optional)</span>
            </label>
            <input
              type="text"
              className="form-input-modern"
              value={tags}
              onChange={(e) => setTags(e.target.value)}
              placeholder="morning, scenic, dog-friendly"
            />
            <div className="form-hint">Separate tags with commas</div>
          </div>

          {/* Notes */}
          <div className="form-group-modern">
            <label className="form-label-modern">
              <span className="form-label-text">Notes</span>
              <span className="form-label-optional">(optional)</span>
            </label>
            <textarea
              className="form-textarea-modern"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Add any notes about this route..."
              rows={3}
              maxLength={500}
            />
          </div>

          {/* Favorite Toggle */}
          <div className="form-group-modern">
            <label className="favorite-toggle">
              <input
                type="checkbox"
                checked={isFavorite}
                onChange={(e) => setIsFavorite(e.target.checked)}
                className="favorite-checkbox"
              />
              <div className="favorite-toggle-content">
                <div className="favorite-toggle-icon">{isFavorite ? '⭐' : '☆'}</div>
                <div>
                  <div className="favorite-toggle-title">Add to favorites</div>
                  <div className="favorite-toggle-subtitle">Quick access from saved routes</div>
                </div>
              </div>
            </label>
          </div>

          {/* Actions */}
          <div className="save-dialog-actions-modern">
            <button
              type="button"
              className="save-dialog-btn-secondary"
              onClick={onCancel}
            >
              Cancel
            </button>
            <button
              type="submit"
              className="save-dialog-btn-primary"
              disabled={!name.trim()}
            >
              <span className="btn-icon">⭐</span>
              <span>Save Route</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}