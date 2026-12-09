import React from 'react';
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { Box, IconButton, Typography } from '@mui/material';
import { alpha } from '@mui/material/styles';
import { ArrowBack as ArrowBackIcon, ShieldOutlined as ShieldIcon } from '@mui/icons-material';
import { useAuth } from '../components/auth/AuthProvider';
import AdminNav, { currentSection } from '../components/admin/AdminNav';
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
  const { pathname } = useLocation();
  const sections = visibleSections(user);
  const first = sections[0];

  const current = currentSection(sections, pathname);

  return (
    <Box sx={{ minHeight: '100vh', bgcolor: 'background.default', display: 'flex', flexDirection: 'column' }}>
      <Box
        component="header"
        sx={{
          minHeight: 56,
          px: { xs: 1, sm: 3 },
          display: 'flex',
          alignItems: 'center',
          gap: 1.5,
          flexWrap: 'wrap',
          bgcolor: 'surface.sidebar',
          borderBottom: 1,
          borderColor: 'border.default',
        }}
      >
        <IconButton aria-label="Back to chat" onClick={() => navigate('/chat')} size="small" sx={{ color: 'text.muted' }}>
          <ArrowBackIcon fontSize="small" />
        </IconButton>
        <Typography component="h1" sx={{ fontSize: 15, fontWeight: 600 }}>
          Admin
        </Typography>
        {current ? (
          <Box component="nav" aria-label="Breadcrumb" sx={{ display: { xs: 'none', sm: 'flex' }, alignItems: 'center', gap: 1, fontSize: 14 }}>
            <Box component="span" aria-hidden="true" sx={{ color: 'border.strong' }}>/</Box>
            <Box component="span" sx={{ color: 'text.muted' }}>{current.group}</Box>
            <Box component="span" aria-hidden="true" sx={{ color: 'border.strong' }}>/</Box>
            <Box component="span" sx={{ color: 'text.primary' }}>{current.label}</Box>
          </Box>
        ) : null}
        <Box sx={{ flexGrow: 1 }} />
        <Box
          role="note"
          sx={(theme) => ({
            display: 'inline-flex',
            alignItems: 'center',
            gap: 0.75,
            px: 1.25,
            py: 0.5,
            borderRadius: 999,
            fontSize: 12,
            fontWeight: 500,
            color: 'warning.main',
            bgcolor: alpha(theme.palette.warning.main, 0.12),
          })}
        >
          <ShieldIcon sx={{ fontSize: 14 }} />
          Admin mode · changes here can affect system behavior for every user.
        </Box>
      </Box>

      <Box sx={{ flex: 1, display: 'flex', flexDirection: { xs: 'column', md: 'row' }, minHeight: 0 }}>
        {sections.length > 0 ? (
          <Box sx={{ display: { xs: 'block', md: 'flex' }, px: { xs: 2, md: 0 }, pt: { xs: 2, md: 0 } }}>
            <AdminNav sections={sections} />
          </Box>
        ) : null}
        <Box component="main" sx={{ flex: 1, minWidth: 0, px: { xs: 2, sm: 3, md: 5 }, py: { xs: 2, md: 4 } }}>
          <Box sx={{ maxWidth: 1120, mx: 'auto' }}>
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
