import React from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { pathOf } from '../../utils/returnTo';
import { useAuth } from './AuthProvider';
import { CircularProgress, Box } from '@mui/material';
import { hasAnyPermission } from '../../utils/permissions';

const ProtectedRoute = ({ children, requireAdmin = false, requireAnyPermission = false }) => {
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

  // `true`: any site permission; an array: any one of those.
  if (requireAnyPermission) {
    const list = Array.isArray(requireAnyPermission) ? requireAnyPermission : undefined;
    if (!hasAnyPermission(user, list)) return <Navigate to="/" replace />;
  }

  return children;
};

export default ProtectedRoute;

