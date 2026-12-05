import React from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { pathOf } from '../../utils/returnTo';
import { useAuth } from './AuthProvider';
import { CircularProgress, Box } from '@mui/material';

const ProtectedRoute = ({ children, requireAdmin = false }) => {
  const { isAuthenticated, loading, user } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <Box
        sx={{
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          minHeight: '100vh',
        }}
      >
        <CircularProgress />
      </Box>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" replace state={{ from: pathOf(location) }} />;
  }

  if (requireAdmin && (!user || !user.roles || !user.roles.includes('admin'))) {
    return <Navigate to="/" replace />;
  }

  return children;
};

export default ProtectedRoute;

