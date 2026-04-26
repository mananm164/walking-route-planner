import React, { useState } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import { MapContainer, TileLayer } from 'react-leaflet';
import { Map, User, Lock, Eye, EyeOff, AlertCircle, ArrowRight } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import 'leaflet/dist/leaflet.css';
import '../styles/Auth.css';

export default function Login() {
  const navigate = useNavigate();
  const { login, loading, error: authError } = useAuth();

  const [formData, setFormData]         = useState({ username: '', password: '' });
  const [errors, setErrors]             = useState({});
  const [showPassword, setShowPassword] = useState(false);

  const handleChange = (e) => {
    const { name, value } = e.target;
    setFormData(prev => ({ ...prev, [name]: value }));
    if (errors[name]) setErrors(prev => ({ ...prev, [name]: '' }));
  };

  const validate = () => {
    const e = {};
    if (!formData.username.trim()) e.username = 'Username is required';
    if (!formData.password)        e.password = 'Password is required';
    setErrors(e);
    return Object.keys(e).length === 0;
  };

  const handleSubmit = async (ev) => {
    ev.preventDefault();
    if (!validate()) return;
    const result = await login(formData.username, formData.password);
    if (result.success) navigate('/');
  };

  return (
    <>
      {/* Live map background */}
      <div className="auth-map-bg">
        <MapContainer
          center={[53.4850, -2.2600]}
          zoom={13}
          zoomControl={false}
          dragging={false}
          scrollWheelZoom={false}
          doubleClickZoom={false}
          touchZoom={false}
          keyboard={false}
          attributionControl={false}
          style={{ height: '100%', width: '100%' }}
        >
          <TileLayer url="https://tiles.stadiamaps.com/tiles/outdoors/{z}/{x}/{y}{r}.png" />
        </MapContainer>
        <div className="auth-map-overlay" />
      </div>

    <div className="auth-container">
      <div className="auth-card">

        <div className="auth-logo">
          <Map size={22} />
        </div>

        <div className="auth-header">
          <h1 className="auth-title">Welcome back</h1>
          <p className="auth-subtitle">Sign in to your account</p>
        </div>

        {authError && (
          <div className="auth-error">
            <AlertCircle size={14} />
            <span>{authError}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="auth-form">

          <div className="form-group">
            <label className="form-label" htmlFor="username">Username</label>
            <div className="input-wrapper">
              <span className="input-icon"><User size={14} /></span>
              <input
                type="text" id="username" name="username"
                className={`form-input${errors.username ? ' error' : ''}`}
                value={formData.username} onChange={handleChange}
                placeholder="Your username"
                disabled={loading} autoComplete="username"
              />
            </div>
            {errors.username && <span className="form-error">{errors.username}</span>}
          </div>

          <div className="form-group">
            <label className="form-label" htmlFor="password">Password</label>
            <div className="input-wrapper password-input-wrapper">
              <span className="input-icon"><Lock size={14} /></span>
              <input
                type={showPassword ? 'text' : 'password'}
                id="password" name="password"
                className={`form-input${errors.password ? ' error' : ''}`}
                value={formData.password} onChange={handleChange}
                placeholder="Your password"
                disabled={loading} autoComplete="current-password"
              />
              <button
                type="button" className="password-toggle"
                onClick={() => setShowPassword(v => !v)} tabIndex={-1}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
              >
                {showPassword ? <EyeOff size={14} /> : <Eye size={14} />}
              </button>
            </div>
            {errors.password && <span className="form-error">{errors.password}</span>}
          </div>

          <button type="submit" className="auth-submit-btn" disabled={loading}>
            {loading
              ? <><div className="btn-spinner" /> Signing in…</>
              : <>Sign In <ArrowRight size={14} /></>}
          </button>

        </form>

        <div className="auth-footer">
          <p className="auth-footer-text">
            No account?{' '}
            <Link to="/register" className="auth-link">Create one</Link>
          </p>
        </div>

      </div>
    </div>
    </>
  );
}
