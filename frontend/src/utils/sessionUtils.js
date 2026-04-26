/**
 * Session Management for Anonymous Users
 * Generates and persists a unique session ID in localStorage
 */

const SESSION_KEY = 'anonymous_session_id';

/**
 * Generate a unique session ID
 */
function generateSessionId() {
  return `anon_${Date.now()}_${Math.random().toString(36).substring(2, 15)}`;
}

/**
 * Get or create session ID for anonymous users
 * @returns {string} Session ID
 */
export function getSessionId() {
  let sessionId = localStorage.getItem(SESSION_KEY);
  
  if (!sessionId) {
    sessionId = generateSessionId();
    localStorage.setItem(SESSION_KEY, sessionId);
  }
  
  return sessionId;
}

/**
 * Clear session ID (when user logs in)
 */
export function clearSessionId() {
  localStorage.removeItem(SESSION_KEY);
}

/**
 * Check if user is anonymous (no auth token)
 */
export function isAnonymous() {
  const token = localStorage.getItem('auth_token');
  return !token;
}