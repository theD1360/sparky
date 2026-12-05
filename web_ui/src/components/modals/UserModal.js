import React, { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { changePassword } from '../../services/api';
import { useMe } from '../../query/hooks/useMe';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  Box,
  Typography,
  Avatar,
  IconButton,
  Chip,
  Alert,
  TextField,
  Collapse,
  Tooltip,
} from '@mui/material';
import { useTheme } from '@mui/material/styles';
import {
  Close as CloseIcon,
  ContentCopy as CopyIcon,
  Logout as LogoutIcon,
  Lock as LockIcon,
  ExpandMore as ExpandMoreIcon,
  ExpandLess as ExpandLessIcon,
} from '@mui/icons-material';
import { useAuth } from '../auth/AuthProvider';
import { useNavigate } from 'react-router-dom';

/**
 * User profile modal - shows user information and preferences
 * @param {boolean} isOpen - Whether modal is open
 * @param {function} onClose - Callback to close modal
 */
function UserModal({ isOpen, onClose }) {
  const theme = useTheme();
  const { user: authUser, logout, isAuthenticated } = useAuth();
  // The account as the server has it now; the sign-in copy shows until the first fetch lands.
  const { data: me } = useMe();
  const user = me || authUser;
  const passwordMutation = useMutation({
    mutationFn: ({ currentPassword, newPassword }) => changePassword(currentPassword, newPassword),
  });
  const navigate = useNavigate();
  const [loggingOut, setLoggingOut] = useState(false);
  const [showPasswordChange, setShowPasswordChange] = useState(false);
  const [passwordForm, setPasswordForm] = useState({
    currentPassword: '',
    newPassword: '',
    confirmPassword: '',
  });
  const [passwordError, setPasswordError] = useState('');
  const [passwordNotice, setPasswordNotice] = useState('');
  const [idCopied, setIdCopied] = useState(false);

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      logout();
      onClose();
      navigate('/login');
    } catch (error) {
      console.error('Logout error:', error);
    } finally {
      setLoggingOut(false);
    }
  };

  if (!isAuthenticated || !user) {
    return null;
  }

  // The API sends ISO 8601 (UTC). A value without an offset is treated as UTC. Returns '' when missing or invalid.
  const parseApiDate = (value) => {
    if (!value) return null;
    const text = String(value);
    const date = new Date(/(Z|[+-]\d{2}:?\d{2})$/.test(text) ? text : `${text}Z`);
    return Number.isNaN(date.getTime()) ? null : date;
  };
  const formatMemberSince = (value) => {
    const date = parseApiDate(value);
    return date ? new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date) : '';
  };
  const formatLastLogin = (value) => {
    const date = parseApiDate(value);
    return date ? new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date) : '';
  };
  const memberSince = formatMemberSince(user.created_at);
  const lastLogin = formatLastLogin(user.last_login);

  const getInitials = (username) => {
    if (!username) return 'U';
    return username.substring(0, 2).toUpperCase();
  };

  const handleCopyId = async () => {
    try {
      await navigator.clipboard.writeText(user.id);
      setIdCopied(true);
      setTimeout(() => setIdCopied(false), 1500);
    } catch (error) {
      console.error('Could not copy user id:', error);
    }
  };

  const resetPasswordForm = () => {
    setPasswordError('');
    setPasswordForm({ currentPassword: '', newPassword: '', confirmPassword: '' });
  };

  const handlePasswordChange = async () => {
    setPasswordError('');
    setPasswordNotice('');
    
    // Validation
    if (!passwordForm.currentPassword || !passwordForm.newPassword || !passwordForm.confirmPassword) {
      setPasswordError('All fields are required');
      return;
    }

    if (passwordForm.newPassword !== passwordForm.confirmPassword) {
      setPasswordError('New passwords do not match');
      return;
    }

    if (passwordForm.newPassword.length < 8) {
      setPasswordError('Password must be at least 8 characters long');
      return;
    }

    try {
      await passwordMutation.mutateAsync({
        currentPassword: passwordForm.currentPassword,
        newPassword: passwordForm.newPassword,
      });
      // Success - reset form and close
      setPasswordForm({
        currentPassword: '',
        newPassword: '',
        confirmPassword: '',
      });
      setShowPasswordChange(false);
      setPasswordError('');
      setPasswordNotice('Password updated');
    } catch (error) {
      if (typeof error.status === 'number') {
        setPasswordError(error.detail || 'Failed to change password');
      } else {
        console.error('Password change error:', error);
        setPasswordError('Network error. Please try again.');
      }
    }
  };

  const detailLabelSx = { fontSize: 12, color: 'text.muted' };
  const detailValueSx = { fontSize: 14, color: 'text.primary' };

  return (
    <Dialog
      open={isOpen}
      onClose={onClose}
      maxWidth="xs"
      fullWidth
      aria-labelledby="account-title"
      PaperProps={{ sx: { maxWidth: 520 } }}
    >
      <DialogTitle
        id="account-title"
        sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', pr: 1 }}
      >
        Account
        <IconButton aria-label="Close account" onClick={onClose}>
          <CloseIcon fontSize="small" />
        </IconButton>
      </DialogTitle>

      <DialogContent sx={{ px: 0, pb: 0 }}>
        {/* Profile header */}
        <Box
          sx={{
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            gap: 0.5,
            px: 3,
            pt: 1,
            pb: 3,
            textAlign: 'center',
          }}
        >
          <Avatar
            sx={{
              width: 56,
              height: 56,
              mb: 1,
              fontSize: 20,
              fontWeight: 600,
              bgcolor: 'surface.selected',
              color: 'text.primary',
            }}
          >
            {getInitials(user.username)}
          </Avatar>
          <Typography sx={{ fontSize: 20, fontWeight: 600, lineHeight: 1.3 }}>
            {user.username}
          </Typography>
          <Typography sx={{ fontSize: 14, color: 'text.muted', overflowWrap: 'anywhere' }}>
            {user.email}
          </Typography>
          <Box sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', justifyContent: 'center', pt: 1 }}>
            {user.roles &&
              user.roles.map((role) => (
                <Chip key={role} label={role} size="small" variant="outlined" />
              ))}
            {user.is_verified && (
              <Chip label="Verified" size="small" variant="outlined" color="success" />
            )}
          </Box>
        </Box>

        {(!user.is_active || !user.is_verified) && (
          <Box sx={{ px: 3, pb: 2, display: 'flex', flexDirection: 'column', gap: 1 }}>
            {!user.is_active && (
              <Alert severity="warning">
                Your account is inactive. Contact an administrator.
              </Alert>
            )}
            {!user.is_verified && (
              <Alert severity="info">Your email address has not been verified yet.</Alert>
            )}
          </Box>
        )}

        {/* Details */}
        <Box
          component="dl"
          sx={{
            m: 0,
            px: 3,
            display: 'grid',
            gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr' },
            columnGap: 3,
            borderTop: 1,
            borderColor: 'border.default',
          }}
        >
          <Box
            sx={{
              py: 1.5,
              borderBottom: 1,
              borderColor: 'border.default',
              gridColumn: '1 / -1',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 1,
            }}
          >
            <Box sx={{ minWidth: 0 }}>
              <Box component="dt" sx={detailLabelSx}>
                User ID
              </Box>
              <Box
                component="dd"
                sx={{
                  m: 0,
                  fontSize: 13,
                  fontFamily: theme.typography.fontFamilyMono,
                  overflowWrap: 'anywhere',
                }}
              >
                {user.id}
              </Box>
            </Box>
            <Tooltip title={idCopied ? 'Copied' : 'Copy user ID'}>
              <IconButton aria-label="Copy user ID" onClick={handleCopyId}>
                <CopyIcon fontSize="small" />
              </IconButton>
            </Tooltip>
          </Box>
          {memberSince && (
            <Box sx={{ py: 1.5, borderBottom: 1, borderColor: 'border.default' }}>
              <Box component="dt" sx={detailLabelSx}>
                Member since
              </Box>
              <Box component="dd" sx={{ m: 0, ...detailValueSx }}>
                {memberSince}
              </Box>
            </Box>
          )}
          {lastLogin && (
            <Box sx={{ py: 1.5, borderBottom: 1, borderColor: 'border.default' }}>
              <Box component="dt" sx={detailLabelSx}>
                Last login
              </Box>
              <Box component="dd" sx={{ m: 0, ...detailValueSx }}>
                {lastLogin}
              </Box>
            </Box>
          )}
        </Box>

        {/* Change password */}
        <Box sx={{ px: 3, pt: 2.5, pb: 3, display: 'flex', flexDirection: 'column', gap: 2 }}>
          {passwordNotice && !showPasswordChange && (
            <Alert severity="success" onClose={() => setPasswordNotice('')}>
              {passwordNotice}
            </Alert>
          )}
          <Button
            fullWidth
            variant="outlined"
            startIcon={<LockIcon fontSize="small" />}
            endIcon={showPasswordChange ? <ExpandLessIcon /> : <ExpandMoreIcon />}
            aria-expanded={showPasswordChange}
            aria-controls="change-password-panel"
            onClick={() => {
              setShowPasswordChange(!showPasswordChange);
              setPasswordNotice('');
              resetPasswordForm();
            }}
            sx={{
              justifyContent: 'space-between',
              borderRadius: '10px',
              px: 2,
              '& .MuiButton-startIcon': { mr: 1.25 },
              '& .MuiButton-endIcon': { ml: 'auto', color: 'text.muted' },
            }}
          >
            Change password
          </Button>

          <Collapse in={showPasswordChange} unmountOnExit id="change-password-panel">
            <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              {passwordError && <Alert severity="error">{passwordError}</Alert>}
              <TextField
                fullWidth
                label="Current password"
                type="password"
                autoComplete="current-password"
                value={passwordForm.currentPassword}
                onChange={(e) =>
                  setPasswordForm({ ...passwordForm, currentPassword: e.target.value })
                }
                disabled={passwordMutation.isPending}
              />
              <TextField
                fullWidth
                label="New password"
                type="password"
                autoComplete="new-password"
                value={passwordForm.newPassword}
                onChange={(e) =>
                  setPasswordForm({ ...passwordForm, newPassword: e.target.value })
                }
                disabled={passwordMutation.isPending}
                helperText="Must be at least 8 characters"
              />
              <TextField
                fullWidth
                label="Confirm new password"
                type="password"
                autoComplete="new-password"
                value={passwordForm.confirmPassword}
                onChange={(e) =>
                  setPasswordForm({ ...passwordForm, confirmPassword: e.target.value })
                }
                disabled={passwordMutation.isPending}
              />
              <Box sx={{ display: 'flex', gap: 1.25 }}>
                <Button
                  variant="contained"
                  onClick={handlePasswordChange}
                  disabled={passwordMutation.isPending}
                  sx={{ flex: 1 }}
                >
                  {passwordMutation.isPending ? 'Updating...' : 'Update password'}
                </Button>
                <Button
                  onClick={() => {
                    setShowPasswordChange(false);
                    resetPasswordForm();
                  }}
                  disabled={passwordMutation.isPending}
                  sx={{ flex: 1 }}
                >
                  Cancel
                </Button>
              </Box>
            </Box>
          </Collapse>
        </Box>
      </DialogContent>

      <DialogActions
        sx={{ justifyContent: 'space-between', borderTop: 1, borderColor: 'border.default' }}
      >
        <Button
          onClick={handleLogout}
          color="error"
          startIcon={<LogoutIcon fontSize="small" />}
          disabled={loggingOut}
        >
          {loggingOut ? 'Logging out...' : 'Log out'}
        </Button>
        <Button onClick={onClose} variant="outlined">
          Close
        </Button>
      </DialogActions>
    </Dialog>
  );
}

export default UserModal;
