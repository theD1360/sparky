import React from 'react';
import { Navigate, Route, Routes, useNavigate } from 'react-router-dom';
import { Alert, Box, IconButton, Typography } from '@mui/material';
import { ArrowBack as ArrowBackIcon } from '@mui/icons-material';
import { useAuth } from '../components/auth/AuthProvider';
import AdminNav from '../components/admin/AdminNav';
import { ADMIN_SECTIONS, visibleSections } from '../components/admin/adminSections';
import { NoAccess } from '../components/admin/adminUi';
import { hasPermission } from '../utils/permissions';

/**
 * The admin dashboard, mounted at `/admin/*`: a section menu and one routed pane per section
 * (`/admin/users`, `/roles`, `/teams`, `/invites`, `/mcp`, `/skills`, `/settings`, `/system`, `/audit`). The menu lists only the sections the
 * user's permissions allow; a direct URL to another one shows a "no access" state. `/admin` goes to the first
 * section the user may see.
 */
function Admin() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const sections = visibleSections(user);
  const first = sections[0];

  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default' }}>
      <Box sx={{ borderBottom: 1, borderColor: 'border.default' }}>
        <Box sx={{ maxWidth: 1200, mx: 'auto', px: { xs: 1, sm: 2 }, py: 1, display: 'flex', alignItems: 'center', gap: 1 }}>
          <IconButton aria-label="Back to chat" onClick={() => navigate('/chat')}>
            <ArrowBackIcon />
          </IconButton>
          <Typography component="h1" sx={{ fontSize: 20, fontWeight: 600 }}>
            Admin
          </Typography>
        </Box>
      </Box>

      <Box sx={{ maxWidth: 1200, mx: 'auto', p: { xs: 2, sm: 3 } }}>
        <Alert severity="warning" sx={{ mb: 3 }}>
          Changes here can affect system behavior for every user.
        </Alert>
        <Box sx={{ display: 'flex', flexDirection: { xs: 'column', md: 'row' }, gap: { xs: 0, md: 4 }, alignItems: { md: 'flex-start' } }}>
          {sections.length > 0 ? <AdminNav sections={sections} /> : null}
          <Box component="main" sx={{ flex: 1, minWidth: 0, width: '100%' }}>
            <Routes>
              <Route
                index
                element={
                  first ? (
                    <Navigate to={first.path} replace />
                  ) : (
                    <NoAccess>None of the admin sections is available to your account yet.</NoAccess>
                  )
                }
              />
              {ADMIN_SECTIONS.map(({ path, permission, Component }) => (
                <Route
                  key={path}
                  path={`${path}/*`}
                  element={hasPermission(user, permission) ? <Component /> : <NoAccess />}
                />
              ))}
              <Route path="*" element={<Navigate to="/admin" replace />} />
            </Routes>
          </Box>
        </Box>
      </Box>
    </Box>
  );
}

export default Admin;
