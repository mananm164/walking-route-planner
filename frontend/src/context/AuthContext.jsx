/**
 * Authentication Context
 * Manages user authentication state, JWT tokens, and auth operations
 */

import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { getSessionId, clearSessionId } from '../utils/sessionUtils';

const AuthContext = createContext(null);

// API base URL
const API_BASE = import.meta.env.VITE_API_BASE || '/api';

// Token storage keys
const ACCESS_TOKEN_KEY = 'access_token';
const REFRESH_TOKEN_KEY = 'refresh_token';

/**
 * Parse JWT to extract payload
 */
function parseJwt(token) {
  try {
    const base64Url = token.split('.')[1];
    const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/');
    const jsonPayload = decodeURIComponent(
      atob(base64)
        .split('')
        .map((c) => '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2))
        .join('')
    );
    return JSON.parse(jsonPayload);
  } catch {
    return null;
  }
}

/**
 * Check if token is expired
 */
function isTokenExpired(token) {
  if (!token) return true;
  
  const payload = parseJwt(token);
  if (!payload || !payload.exp) return true;
  
  // Check if token expires in less than 60 seconds
  const expiresAt = payload.exp * 1000;
  return Date.now() >= expiresAt - 60000;
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  /**
   * Get access token from localStorage
   */
  const getAccessToken = useCallback(() => {
    return localStorage.getItem(ACCESS_TOKEN_KEY);
  }, []);

  /**
   * Get refresh token from localStorage
   */
  const getRefreshToken = useCallback(() => {
    return localStorage.getItem(REFRESH_TOKEN_KEY);
  }, []);

  /**
   * Save tokens to localStorage
   */
  const saveTokens = useCallback((access, refresh) => {
    localStorage.setItem(ACCESS_TOKEN_KEY, access);
    if (refresh) {
      localStorage.setItem(REFRESH_TOKEN_KEY, refresh);
    }
  }, []);

  /**
   * Clear tokens from localStorage
   */
  const clearTokens = useCallback(() => {
    localStorage.removeItem(ACCESS_TOKEN_KEY);
    localStorage.removeItem(REFRESH_TOKEN_KEY);
  }, []);

  /**
   * Refresh access token using refresh token
   */
  const refreshAccessToken = useCallback(async () => {
    const refreshToken = getRefreshToken();
    
    if (!refreshToken || isTokenExpired(refreshToken)) {
      clearTokens();
      setUser(null);
      return null;
    }

    try {
      const response = await fetch(`${API_BASE}/auth/token/refresh/`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ refresh: refreshToken }),
      });

      if (!response.ok) {
        throw new Error('Token refresh failed');
      }

      const data = await response.json();
      saveTokens(data.access, null); // Refresh token stays the same
      return data.access;
    } catch (err) {
      console.error('Token refresh error:', err);
      clearTokens();
      setUser(null);
      return null;
    }
  }, [getRefreshToken, clearTokens, saveTokens]);

  /**
   * Make authenticated API request with automatic token refresh
   */
  const authFetch = useCallback(async (url, options = {}) => {
    let accessToken = getAccessToken();

    // Refresh token if expired
    if (isTokenExpired(accessToken)) {
      accessToken = await refreshAccessToken();
      if (!accessToken) {
        throw new Error('Authentication required');
      }
    }

    // Make request with auth header
    const response = await fetch(url, {
      ...options,
      headers: {
        ...options.headers,
        'Authorization': `Bearer ${accessToken}`,
      },
    });

    // If 401, try refreshing token once
    if (response.status === 401) {
      accessToken = await refreshAccessToken();
      if (!accessToken) {
        throw new Error('Authentication required');
      }

      // Retry request with new token
      return fetch(url, {
        ...options,
        headers: {
          ...options.headers,
          'Authorization': `Bearer ${accessToken}`,
        },
      });
    }

    return response;
  }, [getAccessToken, refreshAccessToken]);

  /**
   * Load current user from token
   */
  const loadUser = useCallback(async () => {
    const accessToken = getAccessToken();
    
    if (!accessToken || isTokenExpired(accessToken)) {
      // Try refreshing token
      const newToken = await refreshAccessToken();
      if (!newToken) {
        setLoading(false);
        return;
      }
    }

    try {
      const response = await authFetch(`${API_BASE}/auth/me/`);
      
      if (!response.ok) {
        throw new Error('Failed to load user');
      }

      const userData = await response.json();
      setUser(userData);
    } catch (err) {
      console.error('Load user error:', err);
      clearTokens();
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, [getAccessToken, refreshAccessToken, authFetch, clearTokens]);

  /**
   * Register new user
   */
  const register = useCallback(async (username, email, password, passwordConfirm, firstName = '', lastName = '') => {
    setError(null);
    setLoading(true);

    try {
      const response = await fetch(`${API_BASE}/auth/register/`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          username,
          email,
          password,
          password_confirm: passwordConfirm,
          first_name: firstName,
          last_name: lastName,
        }),
      });

      if (!response.ok) {
        const error = await response.json();
        throw error;
      }

      const data = await response.json();
      
      // Save tokens
      saveTokens(data.tokens.access, data.tokens.refresh);
      setUser(data.user);

      // Claim anonymous routes if they exist
      const sessionId = getSessionId();
      if (sessionId) {
        try {
          await claimAnonymousRoutes(sessionId);
          clearSessionId();
        } catch (err) {
          console.warn('Failed to claim anonymous routes:', err);
        }
      }

      return { success: true, user: data.user };
    } catch (err) {
      const errorMessage = err.username?.[0] || err.email?.[0] || err.password?.[0] || 'Registration failed';
      setError(errorMessage);
      return { success: false, error: errorMessage };
    } finally {
      setLoading(false);
    }
  }, [saveTokens]);

  /**
   * Login user
   */
  const login = useCallback(async (username, password) => {
    setError(null);
    setLoading(true);

    try {
      const response = await fetch(`${API_BASE}/auth/login/`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ username, password }),
      });

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || 'Login failed');
      }

      const data = await response.json();
      
      // Save tokens
      saveTokens(data.access, data.refresh);

      // Load user data
      await loadUser();

      // Claim anonymous routes if they exist
      const sessionId = getSessionId();
      if (sessionId) {
        try {
          await claimAnonymousRoutes(sessionId);
          clearSessionId();
        } catch (err) {
          console.warn('Failed to claim anonymous routes:', err);
        }
      }

      return { success: true };
    } catch (err) {
      const errorMessage = err.message || 'Login failed';
      setError(errorMessage);
      return { success: false, error: errorMessage };
    } finally {
      setLoading(false);
    }
  }, [saveTokens, loadUser]);

  /**
   * Logout user
   */
  const logout = useCallback(async () => {
    try {
      const refreshToken = getRefreshToken();
      
      if (refreshToken) {
        await authFetch(`${API_BASE}/auth/logout/`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
          },
          body: JSON.stringify({ refresh_token: refreshToken }),
        });
      }
    } catch (err) {
      console.warn('Logout request failed:', err);
    } finally {
      clearTokens();
      setUser(null);
    }
  }, [getRefreshToken, authFetch, clearTokens]);

  /**
   * Claim anonymous routes after login/register
   */
  const claimAnonymousRoutes = useCallback(async (sessionId) => {
    try {
      const response = await authFetch(`${API_BASE}/auth/claim-routes/`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({ session_id: sessionId }),
      });

      if (!response.ok) {
        throw new Error('Failed to claim routes');
      }

      const data = await response.json();
      console.log('Claimed routes:', data);
      return data;
    } catch (err) {
      console.error('Claim routes error:', err);
      throw err;
    }
  }, [authFetch]);

  /**
   * Update user profile
   */
  const updateProfile = useCallback(async (updates) => {
    setError(null);
    setLoading(true);

    try {
      const response = await authFetch(`${API_BASE}/auth/profile/`, {
        method: 'PATCH',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(updates),
      });

      if (!response.ok) {
        const error = await response.json();
        throw error;
      }

      const userData = await response.json();
      setUser(userData);
      return { success: true, user: userData };
    } catch (err) {
      const errorMessage = err.email?.[0] || 'Profile update failed';
      setError(errorMessage);
      return { success: false, error: errorMessage };
    } finally {
      setLoading(false);
    }
  }, [authFetch]);

  /**
   * Change password
   */
  const changePassword = useCallback(async (oldPassword, newPassword, newPasswordConfirm) => {
    setError(null);
    setLoading(true);

    try {
      const response = await authFetch(`${API_BASE}/auth/change-password/`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          old_password: oldPassword,
          new_password: newPassword,
          new_password_confirm: newPasswordConfirm,
        }),
      });

      if (!response.ok) {
        const error = await response.json();
        throw error;
      }

      return { success: true };
    } catch (err) {
      const errorMessage = err.old_password?.[0] || err.new_password?.[0] || 'Password change failed';
      setError(errorMessage);
      return { success: false, error: errorMessage };
    } finally {
      setLoading(false);
    }
  }, [authFetch]);

  // Load user on mount
  useEffect(() => {
    loadUser();
  }, [loadUser]);

  // Setup token refresh interval (refresh 5 minutes before expiry)
  useEffect(() => {
    if (!user) return;

    const interval = setInterval(async () => {
      const accessToken = getAccessToken();
      if (isTokenExpired(accessToken)) {
        await refreshAccessToken();
      }
    }, 4 * 60 * 1000); // Check every 4 minutes

    return () => clearInterval(interval);
  }, [user, getAccessToken, refreshAccessToken]);

  const value = {
    user,
    loading,
    error,
    isAuthenticated: !!user,
    register,
    login,
    logout,
    updateProfile,
    changePassword,
    authFetch,
    getAccessToken,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

/**
 * Hook to use auth context
 */
export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return context;
}