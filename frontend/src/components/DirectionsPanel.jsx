// frontend/src/components/DirectionsPanel.jsx
/**
 * DirectionsPanel Component
 * Displays turn-by-turn walking directions in a beautiful sliding panel
 */

import React, { useState } from 'react';
import '../styles/DirectionsPanel.css';

// Helper to get emoji icon for turn type
function getTurnIcon(turnType) {
  const icons = {
    start: '🚶',
    straight: '⬆️',
    'slight left': '↖️',
    left: '⬅️',
    'sharp left': '⤵️',
    'slight right': '↗️',
    right: '➡️',
    'sharp right': '⤴️',
    'u-turn': '🔄',
    continue: '⬆️',
    end: '📍',
  };
  return icons[turnType] || '⬆️';
}

// Helper to format distance
function formatDistance(meters) {
  if (meters === 0) return '';
  if (meters < 1000) {
    return `${Math.round(meters)} m`;
  }
  return `${(meters / 1000).toFixed(1)} km`;
}

// Helper to format duration
function formatDuration(seconds) {
  const minutes = Math.floor(seconds / 60);
  if (minutes === 0) return `${seconds} sec`;
  if (minutes < 60) {
    return `${minutes} min`;
  }
  const hours = Math.floor(minutes / 60);
  const remainingMins = minutes % 60;
  return `${hours}h ${remainingMins}m`;
}

export default function DirectionsPanel({ 
  route, 
  onClose, 
  onStepClick 
}) {
  const [expandedStep, setExpandedStep] = useState(null);

  if (!route) return null;

  const { properties } = route;
  const { from, to, distance_m, duration_s, directions, formatted_distance, formatted_duration } = properties;

  // Filter out start/end for step count
  const navigationSteps = directions.filter(
    d => d.type !== 'start' && d.type !== 'end'
  );

  return (
    <div className="directions-panel">
      {/* Header */}
      <div className="directions-header">
        <div className="directions-route-info">
          <div className="route-endpoints">
            <div className="endpoint start">
              <span className="endpoint-icon">🔵</span>
              <span className="endpoint-name">{from.name}</span>
            </div>
            <div className="route-connector">⋮</div>
            <div className="endpoint end">
              <span className="endpoint-icon">🔴</span>
              <span className="endpoint-name">{to.name}</span>
            </div>
          </div>
        </div>
        <button className="close-btn" onClick={onClose} aria-label="Close directions">
          ✕
        </button>
      </div>

      {/* Summary */}
      <div className="directions-summary">
        <div className="summary-item">
          <span className="summary-icon">📏</span>
          <div>
            <div className="summary-label">Distance</div>
            <div className="summary-value">{formatted_distance || formatDistance(distance_m)}</div>
          </div>
        </div>
        <div className="summary-divider"></div>
        <div className="summary-item">
          <span className="summary-icon">⏱️</span>
          <div>
            <div className="summary-label">Duration</div>
            <div className="summary-value">{formatted_duration || formatDuration(duration_s)}</div>
          </div>
        </div>
        <div className="summary-divider"></div>
        <div className="summary-item">
          <span className="summary-icon">🚶</span>
          <div>
            <div className="summary-label">Mode</div>
            <div className="summary-value">Walking</div>
          </div>
        </div>
      </div>

      {/* Directions Steps */}
      <div className="directions-steps">
        <div className="steps-header">
          <h3>Turn-by-turn Directions</h3>
          <span className="steps-count">{navigationSteps.length} steps</span>
        </div>

        <div className="steps-list">
          {directions.map((step, index) => (
            <div
              key={index}
              className={`direction-step ${step.type} ${expandedStep === index ? 'expanded' : ''}`}
              onClick={() => {
                setExpandedStep(expandedStep === index ? null : index);
                if (onStepClick) {
                  onStepClick(step, index);
                }
              }}
            >
              <div className="step-icon">
                {getTurnIcon(step.type === 'turn' ? step.turn_type : step.type)}
              </div>
              
              <div className="step-content">
                <div className="step-instruction">{step.instruction}</div>
                
                {step.street_name && step.type !== 'start' && step.type !== 'end' && (
                  <div className="step-street">{step.street_name}</div>
                )}
                
                {step.distance_m > 0 && (
                  <div className="step-distance">{formatDistance(step.distance_m)}</div>
                )}
              </div>

              {step.type !== 'start' && step.type !== 'end' && (
                <div className="step-number">{index}</div>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* Footer Actions */}
      <div className="directions-footer">
        <button 
          className="action-btn secondary"
          onClick={() => {
            // Open in external maps as fallback
            const url = `https://www.google.com/maps/dir/?api=1&origin=${from.coordinates[1]},${from.coordinates[0]}&destination=${to.coordinates[1]},${to.coordinates[0]}&travelmode=walking`;
            window.open(url, '_blank');
          }}
        >
          🗺️ Open in Google Maps
        </button>
      </div>
    </div>
  );
}