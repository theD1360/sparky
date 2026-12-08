import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { ThemeProvider } from '@mui/material/styles';
import CssBaseline from '@mui/material/CssBaseline';
import App from './App';
import { Admin, InvitePage, OAuthConsent } from './pages';
import { AuthProvider } from './components/auth/AuthProvider';
import { QueryProvider } from './query/QueryProvider';
import Login from './components/auth/Login';
import Register from './components/auth/Register';
import ProtectedRoute from './components/auth/ProtectedRoute';
import { useAppTheme } from './styles/useAppTheme';
import reportWebVitals from './reportWebVitals';
import { configureTransformers } from './utils/transformersConfig';
import './utils/clearModelCache'; // Import to expose cache utilities globally

// Note: Transformers configuration is now handled in the worker (speechWorker.js)
// This main-thread configuration is kept as a fallback for any other potential uses
// The worker loads and configures transformers independently from CDN
configureTransformers();

// Log cache utilities availability
console.log('🧹 Cache utilities loaded. Use window.clearModelCaches() if models fail to load.');

/**
 * Root component with theme switching support
 */
function Root() {
  const { theme, onAppearanceChange } = useAppTheme();

  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <AuthProvider>
        <QueryProvider>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/register" element={<Register />} />
            {/* Invitation links are public: the page decides between sign up, log in and accept. */}
            <Route path="/invite/:token" element={<InvitePage />} />
            {/* Home page is public - no authentication required */}
            <Route
              path="/"
              element={<App onAppearanceChange={onAppearanceChange} />}
            />
            {/* Chat routes require authentication */}
            <Route
              path="/chat"
              element={
                <ProtectedRoute>
                  <App onAppearanceChange={onAppearanceChange} />
                </ProtectedRoute>
              }
            />
            <Route
              path="/chat/:chatId"
              element={
                <ProtectedRoute>
                  <App onAppearanceChange={onAppearanceChange} />
                </ProtectedRoute>
              }
            />
            {/* Scheduled tasks live inside the app shell (sidebar, header, chat socket for live updates). */}
            <Route
              path="/tasks"
              element={
                <ProtectedRoute>
                  <App onAppearanceChange={onAppearanceChange} />
                </ProtectedRoute>
              }
            />
            {/* The brain map lives in the app shell too (sidebar, header, the socket for knowledge events). */}
            <Route
              path="/brain"
              element={
                <ProtectedRoute>
                  <App onAppearanceChange={onAppearanceChange} />
                </ProtectedRoute>
              }
            />
            {/* Documents live in the app shell too (sidebar, header). */}
            <Route
              path="/documents"
              element={
                <ProtectedRoute>
                  <App onAppearanceChange={onAppearanceChange} />
                </ProtectedRoute>
              }
            />
            <Route
              path="/documents/:docId"
              element={
                <ProtectedRoute>
                  <App onAppearanceChange={onAppearanceChange} />
                </ProtectedRoute>
              }
            />
            {/* OAuth consent: standalone (no chat UI). After login the visitor returns here with ?req= intact. */}
            <Route
              path="/oauth/consent"
              element={
                <ProtectedRoute>
                  <OAuthConsent />
                </ProtectedRoute>
              }
            />
            {/* Admin: any site permission gets in; each section checks its own permission */}
            <Route
              path="/admin/*"
              element={
                <ProtectedRoute requireAnyPermission>
                  <Admin />
                </ProtectedRoute>
              }
            />
          </Routes>
        </QueryProvider>
      </AuthProvider>
    </ThemeProvider>
  );
}

const root = ReactDOM.createRoot(document.getElementById('root'));
root.render(
  <React.StrictMode>
    <BrowserRouter>
      <Root />
    </BrowserRouter>
  </React.StrictMode>
);

reportWebVitals();
