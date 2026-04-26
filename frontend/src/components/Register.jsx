import React, { useState } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import {
  Compass, User, Mail, Lock, Eye, EyeOff,
  AlertCircle, ArrowRight, MapPin, Route, Sparkles,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import '../styles/Auth.css';

export default function Register() {
  const navigate = useNavigate();
  const { register, loading, error: authError } = useAuth();

  const [formData, setFormData] = useState({
    username: '', email: '', password: '', passwordConfirm: '',
    firstName: '', lastName: '',
  });
  const [errors, setErrors]                         = useState({});
  const [showPassword, setShowPassword]             = useState(false);
  const [showPasswordConfirm, setShowPasswordConfirm] = useState(false);

  const handleChange = (e) => {
    const { name, value } = e.target;
    setFormData(prev => ({ ...prev, [name]: value }));
    if (errors[name]) setErrors(prev => ({ ...prev, [name]: '' }));
  };

  const validate = () => {
    const e = {};
    if (!formData.username.trim())                              e.username        = 'Username is required';
    else if (formData.username.length < 3)                     e.username        = 'Username must be at least 3 characters';
    else if (!/^[a-zA-Z0-9_]+$/.test(formData.username))      e.username        = 'Letters, numbers and underscores only';
    if (!formData.email.trim())                                e.email           = 'Email is required';
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(formData.email)) e.email        = 'Enter a valid email address';
    if (!formData.password)                                    e.password        = 'Password is required';
    else if (formData.password.length < 8)                     e.password        = 'Minimum 8 characters';
    if (!formData.passwordConfirm)                             e.passwordConfirm = 'Please confirm your password';
    else if (formData.password !== formData.passwordConfirm)   e.passwordConfirm = 'Passwords do not match';
    setErrors(e);
    return Object.keys(e).length === 0;
  };

  const handleSubmit = async (ev) => {
    ev.preventDefault();
    if (!validate()) return;
    const result = await register(
      formData.username, formData.email,
      formData.password, formData.passwordConfirm,
      formData.firstName, formData.lastName,
    );
    if (result.success) navigate('/');
  };

  return (
    <div className="auth-container">
      <div className="auth-card">

        {/*  Left brand panel  */}
        <div className="auth-brand">
          <div className="auth-brand-logo">
            <div className="auth-brand-icon">
              <Compass size={22} />
            </div>
            <span className="auth-brand-name">WalkRoute</span>
          </div>

          <div className="auth-brand-body">
            <h2 className="auth-brand-headline">
              Your next walk is waiting
            </h2>
            <p className="auth-brand-sub">
              Create an account to save routes, track your history and discover new places nearby.
            </p>
            <div className="auth-brand-features">
              <div className="auth-brand-feature">
                <span className="auth-brand-feature-dot"><Route size={14} /></span>
                Save your favourite routes
              </div>
              <div className="auth-brand-feature">
                <span className="auth-brand-feature-dot"><MapPin size={14} /></span>
                Explore hidden gems
              </div>
              <div className="auth-brand-feature">
                <span className="auth-brand-feature-dot"><Sparkles size={14} /></span>
                AI-powered discovery
              </div>
            </div>
          </div>

          <svg className="auth-brand-illustration" viewBox="0 0 220 80" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
            <circle cx="10"  cy="40" r="5"  fill="white"/>
            <circle cx="70"  cy="15" r="5"  fill="white"/>
            <circle cx="130" cy="55" r="5"  fill="white"/>
            <circle cx="210" cy="25" r="5"  fill="white"/>
            <path d="M10 40 C30 40 50 15 70 15 C90 15 110 55 130 55 C155 55 185 25 210 25"
                  stroke="white" strokeWidth="2" strokeDasharray="5 4" fill="none"/>
          </svg>
        </div>

        {/*  Right form panel  */}
        <div className="auth-form-panel">
          <div className="auth-header">
            <h1 className="auth-title">Create your account</h1>
            <p className="auth-subtitle">Start planning your walking routes</p>
          </div>

          {authError && (
            <div className="auth-error">
              <AlertCircle size={15} />
              <span>{authError}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="auth-form">

            {/* Username */}
            <div className="form-group">
              <label className="form-label" htmlFor="username">Username *</label>
              <div className="input-wrapper">
                <span className="input-icon"><User size={15} /></span>
                <input
                  type="text" id="username" name="username"
                  className={`form-input${errors.username ? ' error' : ''}`}
                  value={formData.username} onChange={handleChange}
                  placeholder="Choose a username" disabled={loading}
                  autoComplete="username"
                />
              </div>
              {errors.username && <span className="form-error">{errors.username}</span>}
            </div>

            {/* Email */}
            <div className="form-group">
              <label className="form-label" htmlFor="email">Email *</label>
              <div className="input-wrapper">
                <span className="input-icon"><Mail size={15} /></span>
                <input
                  type="email" id="email" name="email"
                  className={`form-input${errors.email ? ' error' : ''}`}
                  value={formData.email} onChange={handleChange}
                  placeholder="your.email@example.com" disabled={loading}
                  autoComplete="email"
                />
              </div>
              {errors.email && <span className="form-error">{errors.email}</span>}
            </div>

            {/* First / Last name */}
            <div className="form-row">
              <div className="form-group">
                <label className="form-label" htmlFor="firstName">First Name</label>
                <div className="input-wrapper">
                  <span className="input-icon"><User size={15} /></span>
                  <input
                    type="text" id="firstName" name="firstName"
                    className="form-input"
                    value={formData.firstName} onChange={handleChange}
                    placeholder="John" disabled={loading}
                    autoComplete="given-name"
                  />
                </div>
              </div>
              <div className="form-group">
                <label className="form-label" htmlFor="lastName">Last Name</label>
                <div className="input-wrapper">
                  <span className="input-icon"><User size={15} /></span>
                  <input
                    type="text" id="lastName" name="lastName"
                    className="form-input"
                    value={formData.lastName} onChange={handleChange}
                    placeholder="Doe" disabled={loading}
                    autoComplete="family-name"
                  />
                </div>
              </div>
            </div>

            {/* Password */}
            <div className="form-group">
              <label className="form-label" htmlFor="password">Password *</label>
              <div className="input-wrapper password-input-wrapper">
                <span className="input-icon"><Lock size={15} /></span>
                <input
                  type={showPassword ? 'text' : 'password'}
                  id="password" name="password"
                  className={`form-input${errors.password ? ' error' : ''}`}
                  value={formData.password} onChange={handleChange}
                  placeholder="Create a secure password" disabled={loading}
                  autoComplete="new-password"
                />
                <button type="button" className="password-toggle"
                  onClick={() => setShowPassword(v => !v)} tabIndex={-1}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}>
                  {showPassword ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
              {errors.password
                ? <span className="form-error">{errors.password}</span>
                : <span className="form-hint">Minimum 8 characters</span>}
            </div>

            {/* Confirm password */}
            <div className="form-group">
              <label className="form-label" htmlFor="passwordConfirm">Confirm Password *</label>
              <div className="input-wrapper password-input-wrapper">
                <span className="input-icon"><Lock size={15} /></span>
                <input
                  type={showPasswordConfirm ? 'text' : 'password'}
                  id="passwordConfirm" name="passwordConfirm"
                  className={`form-input${errors.passwordConfirm ? ' error' : ''}`}
                  value={formData.passwordConfirm} onChange={handleChange}
                  placeholder="Re-enter your password" disabled={loading}
                  autoComplete="new-password"
                />
                <button type="button" className="password-toggle"
                  onClick={() => setShowPasswordConfirm(v => !v)} tabIndex={-1}
                  aria-label={showPasswordConfirm ? 'Hide password' : 'Show password'}>
                  {showPasswordConfirm ? <EyeOff size={15} /> : <Eye size={15} />}
                </button>
              </div>
              {errors.passwordConfirm && <span className="form-error">{errors.passwordConfirm}</span>}
            </div>

            <button type="submit" className="auth-submit-btn" disabled={loading}>
              {loading
                ? <><div className="btn-spinner" />Creating account…</>
                : <>Create Account <ArrowRight size={15} /></>}
            </button>
          </form>

          <div className="auth-footer">
            <p className="auth-footer-text">
              Already have an account?{' '}
              <Link to="/login" className="auth-link">Sign in</Link>
            </p>
          </div>
        </div>

      </div>
      <div className="auth-background" aria-hidden="true" />
    </div>
  );
}
