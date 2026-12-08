import React, { useState } from 'react';
import {
  Box,
  Button,
  TextField,
  Typography,
  Alert,
  CircularProgress,
  IconButton,
  InputAdornment,
  Link,
} from '@mui/material';
import VisibilityOutlinedIcon from '@mui/icons-material/VisibilityOutlined';
import VisibilityOffOutlinedIcon from '@mui/icons-material/VisibilityOffOutlined';
import { useAuth } from './AuthProvider';
import { useNavigate, useLocation, useSearchParams, Link as RouterLink } from 'react-router-dom';
import { useRegistrationInfo } from '../../query/hooks/useTeams';
import { SparkMark } from '../common';

const Register = () => {
  const [username, setUsername] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const { register } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const inviteToken = searchParams.get('invite') || '';
  const registration = useRegistrationInfo();
  // Invite-only sign-up: no form without an invitation (the first account is always allowed; the server decides).
  const byInvitation = Boolean(
    registration.data && registration.data.mode === 'invite' && !registration.data.first_user && !inviteToken
  );

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (loading) return;
    setError('');

    // Validation
    if (password !== confirmPassword) {
      setError('Passwords do not match');
      return;
    }

    if (password.length < 8) {
      setError('Password must be at least 8 characters long');
      return;
    }

    setLoading(true);

    const result = await register(username, email, password, inviteToken);
    setLoading(false);

    if (result.success) {
      // Redirect to login
      navigate('/login', {
        state: {
          message: 'Registration successful. Please login.',
          from: inviteToken ? '/chat' : location.state && location.state.from,
        },
      });
    } else {
      setError(result.error || 'Registration failed');
    }
  };

  return (
    <Box
      sx={{
        minHeight: '100vh',
        bgcolor: 'background.default',
        color: 'text.primary',
        display: 'flex',
        justifyContent: 'center',
        alignItems: 'center',
        px: 3,
        py: 4,
        boxSizing: 'border-box',
      }}
    >
      <Box sx={{ width: '100%', maxWidth: 400 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, mb: 3 }}>
          <SparkMark size={32} />
          <Typography component="span" sx={{ fontWeight: 600, fontSize: 18, letterSpacing: '-0.01em' }}>
            Sparky
          </Typography>
        </Box>

        <Typography component="h1" sx={{ m: 0, mb: 3, fontSize: 22, fontWeight: 600 }}>
          Create your account
        </Typography>

        {byInvitation ? (
          <Alert severity="info" sx={{ mb: 2 }}>
            <Typography component="h2" sx={{ fontSize: 16, fontWeight: 600 }}>
              Sign-up is by invitation
            </Typography>
            <Typography sx={{ fontSize: 14 }}>
              Ask an administrator for an invitation link, then open it to create your account.
            </Typography>
          </Alert>
        ) : null}

        {error && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}

        {byInvitation ? null : (
        <Box component="form" onSubmit={handleSubmit}>
          <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            <TextField
              fullWidth
              id="username"
              name="username"
              label="Username"
              autoFocus
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
              disabled={loading}
              autoComplete="username"
            />
            <TextField
              fullWidth
              id="email"
              name="email"
              label="Email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
              disabled={loading}
              autoComplete="email"
            />
            <TextField
              fullWidth
              id="password"
              name="password"
              label="Password"
              type={showPassword ? 'text' : 'password'}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
              disabled={loading}
              autoComplete="new-password"
              helperText="Must be at least 8 characters"
              InputProps={{
                endAdornment: (
                  <InputAdornment position="end">
                    <IconButton
                      edge="end"
                      onClick={() => setShowPassword((s) => !s)}
                      aria-label={showPassword ? 'Hide password' : 'Show password'}
                    >
                      {showPassword ? <VisibilityOffOutlinedIcon /> : <VisibilityOutlinedIcon />}
                    </IconButton>
                  </InputAdornment>
                ),
              }}
            />
            <TextField
              fullWidth
              id="confirm-password"
              name="confirm-password"
              label="Confirm password"
              type={showConfirm ? 'text' : 'password'}
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              required
              disabled={loading}
              autoComplete="new-password"
              InputProps={{
                endAdornment: (
                  <InputAdornment position="end">
                    <IconButton
                      edge="end"
                      onClick={() => setShowConfirm((s) => !s)}
                      aria-label={showConfirm ? 'Hide password' : 'Show password'}
                    >
                      {showConfirm ? <VisibilityOffOutlinedIcon /> : <VisibilityOutlinedIcon />}
                    </IconButton>
                  </InputAdornment>
                ),
              }}
            />
            <Button
              type="submit"
              fullWidth
              variant="contained"
              disabled={loading}
              startIcon={loading ? <CircularProgress size={16} color="inherit" /> : null}
            >
              {loading ? 'Creating account' : 'Create account'}
            </Button>
          </Box>
        </Box>
        )}

        <Box sx={{ mt: 3, display: 'flex', flexDirection: 'column', gap: 1 }}>
          <Typography sx={{ fontSize: 14, color: 'text.secondary' }}>
            Already have an account?{' '}
            <Link component={RouterLink} to="/login" state={location.state}>
              Log in
            </Link>
          </Typography>
          <Link component={RouterLink} to="/" sx={{ fontSize: 14, color: 'text.muted' }}>
            Back to home
          </Link>
        </Box>
      </Box>
    </Box>
  );
};

export default Register;
