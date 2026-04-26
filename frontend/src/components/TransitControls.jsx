import React from 'react';
import '../styles/Transit.css';

const TransitControls = ({ 
  transitEnabled, 
  onToggleTransit, 
  filters, 
  onFilterChange 
}) => {
  return (
    <div className="transit-controls">
      <div className="transit-controls-header">
        <h4 className="transit-controls-title">Transit Display</h4>
        <label className="transit-toggle">
          <input
            type="checkbox"
            checked={transitEnabled}
            onChange={(e) => onToggleTransit(e.target.checked)}
          />
          <span className="toggle-label">
            {transitEnabled ? 'On' : 'Off'}
          </span>
        </label>
      </div>

      {transitEnabled && (
        <div className="transit-filters">
          <div className="filter-label">Show on map:</div>
          <div className="filter-options">
            <label className={`filter-option ${filters.showBus ? 'active' : ''}`}>
              <input
                type="checkbox"
                checked={filters.showBus}
                onChange={(e) => onFilterChange('showBus', e.target.checked)}
              />
              <span className="filter-icon">🚌</span>
              <span className="filter-text">Bus</span>
            </label>

            <label className={`filter-option ${filters.showTram ? 'active' : ''}`}>
              <input
                type="checkbox"
                checked={filters.showTram}
                onChange={(e) => onFilterChange('showTram', e.target.checked)}
              />
              <span className="filter-icon">🚊</span>
              <span className="filter-text">Tram</span>
            </label>

            <label className={`filter-option ${filters.showTrain ? 'active' : ''}`}>
              <input
                type="checkbox"
                checked={filters.showTrain}
                onChange={(e) => onFilterChange('showTrain', e.target.checked)}
              />
              <span className="filter-icon">🚂</span>
              <span className="filter-text">Train</span>
            </label>
          </div>
        </div>
      )}

      <div className="transit-info">
        <span className="info-icon">ℹ️</span>
        <span className="info-text">
          {transitEnabled 
            ? 'Transit stops visible on map' 
            : 'Enable to see stops on map'}
        </span>
      </div>
    </div>
  );
};

export default TransitControls;