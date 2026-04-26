/**
 * DiscoverySearchBar.jsx
 * Natural language search for POI-based route discovery
 */

import { useState } from 'react';
import '../styles/DiscoverySearchBar.css';

export default function DiscoverySearchBar({ 
  onSearch, 
  loading = false,
  startLocation 
}) {
  const [query, setQuery] = useState('');
  const [timeMin, setTimeMin] = useState(60);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [routeType, setRouteType] = useState('loop');      
  const [includeMultiPoi, setIncludeMultiPoi] = useState(false);

  const handleSubmit = (e) => {
    e.preventDefault();
    if (!query.trim()) return;
    onSearch({
      query: query.trim(),
      time_min: timeMin,
      route_type: routeType,
      include_multi_poi: includeMultiPoi,
    });
  };
  
  const suggestions = [
    { text: 'cafes near me', icon: '☕' },
    { text: 'pubs with outdoor seating', icon: '🍺' },
    { text: 'walk along the canal', icon: '🛶' },
    { text: 'parks for relaxing', icon: '🌳' },
    { text: 'somewhere to grab lunch', icon: '🍽️' },
    { text: 'nice view over the city', icon: '🏙️' },
  ];

  const handleSuggestionClick = (text) => {
    setQuery(text);
    onSearch({
      query: text,
      time_min: timeMin,
      route_type: routeType,
      include_multi_poi: includeMultiPoi,
    });
  };

  return (
    <div className="discovery-search-bar">
      <div className="discovery-search-header">
        <h3 className="discovery-search-title">
          <span className="discovery-icon">🔍</span>
          Discover Routes
        </h3>
        <p className="discovery-search-subtitle">
          Search for places in natural language
        </p>
      </div>

      <form onSubmit={handleSubmit} className="discovery-search-form">
        <div className="discovery-input-wrapper">
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="e.g., 'cafes with wifi for working'"
            className="discovery-search-input"
            disabled={loading || !startLocation}
          />
          <button 
            type="submit" 
            className="discovery-search-btn"
            disabled={loading || !query.trim() || !startLocation}
          >
            {loading ? 'Searching...' : 'Discover'}
          </button>
        </div>

        {!startLocation && (
          <div className="discovery-warning">
            ⚠️ Please set a start location first
          </div>
        )}

        {/* Quick suggestions */}
        <div className="discovery-suggestions">
          <div className="suggestions-label">Try:</div>
          <div className="suggestions-grid">
            {suggestions.map((sug, i) => (
              <button
                key={i}
                type="button"
                onClick={() => handleSuggestionClick(sug.text)}
                className="suggestion-chip"
                disabled={loading || !startLocation}
              >
                <span className="suggestion-icon">{sug.icon}</span>
                <span className="suggestion-text">{sug.text}</span>
              </button>
            ))}
          </div>
        </div>

        {/* Advanced options toggle */}
        <button
          type="button"
          onClick={() => setShowAdvanced(!showAdvanced)}
          className="advanced-toggle"
        >
          {showAdvanced ? '▼' : '▶'} Advanced Options
        </button>

        {showAdvanced && (
          <div className="advanced-options">
            {/* Time budget */}
            <div className="control-group">
              <label className="control-label">
                Time Budget: {timeMin} minutes
              </label>
              <input
                type="range"
                min={15}
                max={240}
                step={15}
                value={timeMin}
                onChange={(e) => setTimeMin(Number(e.target.value))}
                className="time-slider"
              />
              <div className="slider-labels">
                <span>15m</span>
                <span>2h</span>
                <span>4h</span>
              </div>
            </div>

            {/* Route type toggle */}
            <div className="control-group" style={{ marginTop: '12px' }}>
              <label className="control-label">Route type</label>
              <div style={{ display: 'flex', gap: '8px', marginTop: '4px' }}>
                <button
                  type="button"
                  onClick={() => setRouteType('loop')}
                  style={{
                    flex: 1, padding: '7px', borderRadius: '7px', border: 'none',
                    fontSize: '12px', fontWeight: '600', cursor: 'pointer',
                    background: routeType === 'loop' ? '#3b82f6' : '#f3f4f6',
                    color: routeType === 'loop' ? 'white' : '#6b7280',
                  }}
                >
                  🔄 Circular loop
                </button>
                <button
                  type="button"
                  onClick={() => setRouteType('one_way')}
                  style={{
                    flex: 1, padding: '7px', borderRadius: '7px', border: 'none',
                    fontSize: '12px', fontWeight: '600', cursor: 'pointer',
                    background: routeType === 'one_way' ? '#3b82f6' : '#f3f4f6',
                    color: routeType === 'one_way' ? 'white' : '#6b7280',
                  }}
                >
                  ➡️ One-way
                </button>
              </div>
            </div>

            {/* Multi-POI toggle */}
            <div className="control-group" style={{ marginTop: '12px' }}>
              <label style={{
                display: 'flex', alignItems: 'center', gap: '8px',
                cursor: 'pointer', fontSize: '13px', color: '#374151',
              }}>
                <input
                  type="checkbox"
                  checked={includeMultiPoi}
                  onChange={(e) => setIncludeMultiPoi(e.target.checked)}
                  style={{ width: '15px', height: '15px', cursor: 'pointer' }}
                />
                <span>
                  <strong>Multi-stop routes</strong>
                  <span style={{ color: '#6b7280', fontWeight: 'normal' }}> – visit 2–3 places in one walk</span>
                </span>
              </label>
            </div>
          </div>
        )}
      </form>
    </div>
  );
}