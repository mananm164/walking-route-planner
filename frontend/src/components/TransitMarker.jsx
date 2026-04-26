/**
 * TransitMarker Component
 * Individual transit stop marker for the map
 */

import React from 'react';
import { Marker, Popup } from 'react-leaflet';
import L from 'leaflet';
import { getStopColor, getStopIcon } from '../utils/transitUtils';

/**
 * Create custom divIcon for transit stops
 */
function createStopIcon(stopType){
    const color = getStopColor(stopType)
    const emoji = getStopIcon(stopType);

    return L.divIcon({
        className : 'transit-marker',
        html : `
            <div class="transit-marker-inner" style="background-color: ${color}">
                <span class="transit-icon">${emoji}</span>
            </div>
            `,
        iconSize: [30, 30],
        iconAnchor: [15, 15],
        popupAnchor: [0, -15],
    });
}

/**
 * TransitMarker Component
 */
export default function TransitMarker({stop, onStopClick}){
    const {geometry, properties} = stop;
    const [lon, lat] = geometry.coordinates;
    const {stop_id, stop_name, stop_type} = properties;

    const icon = createStopIcon(stop_type);

    const handleClick = () => {
        if (onStopClick){
            onStopClick(stop);
        }
    };

    return (
        <Marker
        position={[lat, lon]}
        icon={icon}
        eventHandlers={{
            click: handleClick,
        }}
        >
        <Popup>
            <div className="transit-popup">
            <div className="transit-popup-header">
                <span className="transit-popup-icon">{getStopIcon(stop_type)}</span>
                <div>
                <div className="transit-popup-name">{stop_name}</div>
                <div className="transit-popup-type">{stop_type.toUpperCase()}</div>
                </div>
            </div>
            <button 
                className="transit-popup-button"
                onClick={handleClick}
            >
                View Departures
            </button>
            </div>
        </Popup>
        </Marker>
    );
}



