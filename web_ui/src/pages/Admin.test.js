import React from 'react';
import { render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { ThemeProvider } from '@mui/material/styles';
import { createAppTheme } from '../styles/themes';
import ProtectedRoute from '../components/auth/ProtectedRoute';
import Admin from './Admin';

let mockUser;
jest.mock('../components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: mockUser, token: 't', isAuthenticated: Boolean(mockUser), loading: false }),
}));
jest.mock('../components/admin/UsersPane', () => () => <div>users pane</div>);
jest.mock('../components/admin/RolesPane', () => () => <div>roles pane</div>);
jest.mock('../components/admin/McpServersPane', () => () => <div>mcp pane</div>);
jest.mock('../components/admin/AdminSkillsPane', () => () => <div>skills pane</div>);
jest.mock('../components/admin/EnvironmentPane', () => () => <div>env pane</div>);
jest.mock('../components/admin/SystemPane', () => () => <div>system pane</div>);
jest.mock('../components/admin/AuditPane', () => () => <div>audit pane</div>);

const Where = () => <div data-testid="where">{useLocation().pathname}</div>;

const renderAt = (path, permissions) => {
  mockUser = { id: 'u', username: 'x', roles: [], permissions };
  render(
    <ThemeProvider theme={createAppTheme({ mode: 'dark', accent: 'spark' })}>
      <MemoryRouter initialEntries={[path]}>
        <Where />
        <Routes>
          <Route path="/" element={<div>home</div>} />
          <Route
            path="/admin/*"
            element={
              <ProtectedRoute requireAnyPermission>
                <Admin />
              </ProtectedRoute>
            }
          />
        </Routes>
      </MemoryRouter>
    </ThemeProvider>
  );
};

const nav = () => screen.getByRole('navigation', { name: 'Admin sections' });
const linkNames = () => within(nav()).getAllByRole('link').map((a) => a.textContent);

test('lists only the sections the permissions allow', () => {
  renderAt('/admin/users', ['users.view', 'system.view']);
  expect(linkNames()).toEqual(['Users', 'System']);
});

test('the admin role (all permissions) sees every section', () => {
  renderAt('/admin/users', [
    'users.view', 'users.manage', 'roles.manage', 'mcp.manage', 'skills.manage', 'settings.manage', 'system.view',
  ]);
  expect(linkNames()).toEqual(['Users', 'Roles', 'MCP servers', 'Skills', 'Settings', 'System']);
});

test('/admin redirects to the first section the user may see', () => {
  renderAt('/admin', ['mcp.manage', 'settings.manage']);
  expect(screen.getByTestId('where')).toHaveTextContent('/admin/mcp');
  expect(screen.getByText('mcp pane')).toBeInTheDocument();
});

test('a section without the permission shows a no-access state', () => {
  renderAt('/admin/roles', ['users.view']);
  expect(screen.getByRole('heading', { name: 'No access' })).toBeInTheDocument();
  expect(screen.queryByText('roles pane')).not.toBeInTheDocument();
  expect(linkNames()).toEqual(['Users']);
});

test('without any site permission /admin sends the user home', () => {
  renderAt('/admin/users', []);
  expect(screen.getByText('home')).toBeInTheDocument();
});

test('an unknown section goes back to /admin and on to the first section', () => {
  renderAt('/admin/nope', ['skills.manage']);
  expect(screen.getByTestId('where')).toHaveTextContent('/admin/skills');
});

test('the Audit log section needs audit.view', () => {
  renderAt('/admin/audit', ['audit.view']);
  expect(linkNames()).toEqual(['Audit log']);
  expect(screen.getByText('audit pane')).toBeInTheDocument();
});

test('without audit.view the Audit log URL shows no access', () => {
  renderAt('/admin/audit', ['system.view']);
  expect(linkNames()).toEqual(['System']);
  expect(screen.queryByText('audit pane')).not.toBeInTheDocument();
});
