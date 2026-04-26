import React from "react";
import { BrowserRouter as Router, Routes, Route } from "react-router-dom";
import { AuthProvider } from "./context/AuthContext";
import MapView from "./components/MapView";
import Login from "./components/Login";
import Register from "./components/Register";
import ProtectedRoute, { PublicOnlyRoute } from "./components/ProtectedRoute";
import "./styles/Transit.css";

export default function App() {
  return (
    <Router>
      <AuthProvider>
        <Routes>
          {/* Public routes - redirect to home if already logged in */}
          <Route 
            path="/login" 
            element={
              <PublicOnlyRoute>
                <Login />
              </PublicOnlyRoute>
            } 
          />
          <Route 
            path="/register" 
            element={
              <PublicOnlyRoute>
                <Register />
              </PublicOnlyRoute>
            } 
          />
          
          {/* Main app - accessible to everyone (anonymous + authenticated) */}
          <Route path="/" element={<MapView />} />
          
          {/* Optional: Protected routes (if you add profile page later) */}
          {/* 
          <Route 
            path="/profile" 
            element={
              <ProtectedRoute>
                <ProfilePage />
              </ProtectedRoute>
            } 
          /> 
          */}
        </Routes>
      </AuthProvider>
    </Router>
  );
}