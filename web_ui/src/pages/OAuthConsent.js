import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Typography,
} from '@mui/material';
import WarningAmberOutlinedIcon from '@mui/icons-material/WarningAmberOutlined';
import { SparkMark } from '../components/common';
import { useAuth } from '../components/auth/AuthProvider';
import {
  usePendingOAuthRequest,
  useApproveOAuthRequest,
  useDenyOAuthRequest,
} from '../query/hooks/useOAuth';
import { redirectTo } from '../utils/redirectTo';

/** Full-screen frame shared by every state: mark and name on top, content in a bordered card. */
function Frame({ children }) {
  return (
    <Box
      sx={{
        minHeight: '100vh',
        bgcolor: 'background.default',
        color: 'text.primary',
        display: 'flex',
        justifyContent: 'center',
        alignItems: { xs: 'flex-start', sm: 'center' },
        px: { xs: 2, sm: 3 },
        py: 4,
        boxSizing: 'border-box',
      }}
    >
      <Box component="main" sx={{ width: '100%', maxWidth: 480 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.25, mb: 3 }}>
          <SparkMark size={32} />
          <Typography component="span" sx={{ fontWeight: 600, fontSize: 18, letterSpacing: '-0.01em' }}>
            Sparky
          </Typography>
        </Box>
        {children}
      </Box>
    </Box>
  );
}

/**
 * One permission: a checkbox row. Sensitive scopes carry a warning chip; disallowed ones explain why;
 * required ones are always ticked, cannot be unticked and are labelled "Required".
 */
function ScopeRow({ scope, checked, disabled, onToggle }) {
  const id = `scope-${scope.name}`;
  const notAllowed = scope.allowed === false;
  const required = scope.required === true && !notAllowed;
  return (
    <Box
      component="li"
      sx={{
        listStyle: 'none',
        display: 'flex',
        alignItems: 'flex-start',
        gap: 0.5,
        py: 1,
        pr: 1.5,
        borderBottom: 1,
        borderColor: 'border.default',
        '&:last-of-type': { borderBottom: 0 },
        ...(scope.sensitive && !notAllowed ? { borderLeft: 3, borderLeftColor: 'warning.main', pl: 0.5 } : {}),
      }}
    >
      <Checkbox
        id={id}
        checked={checked || required}
        disabled={disabled || notAllowed || required}
        onChange={() => onToggle(scope.name)}
        inputProps={{ 'aria-describedby': `${id}-desc` }}
        sx={{ mt: -0.25 }}
      />
      <Box sx={{ minWidth: 0, flex: 1, pt: 0.75, opacity: notAllowed ? 0.7 : 1 }}>
        <Box component="label" htmlFor={id} sx={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 1 }}>
          <Typography
            component="span"
            sx={{ fontFamily: 'fontFamilyMono', fontSize: 14, fontWeight: 600, overflowWrap: 'anywhere' }}
          >
            {scope.name}
          </Typography>
          {required ? <Chip size="small" label="Required" variant="outlined" /> : null}
          {scope.sensitive ? (
            <Chip
              size="small"
              icon={<WarningAmberOutlinedIcon />}
              label="Sensitive"
              sx={{ color: 'warning.main', borderColor: 'warning.main', '& .MuiChip-icon': { color: 'warning.main' } }}
              variant="outlined"
            />
          ) : null}
        </Box>
        <Typography id={`${id}-desc`} sx={{ fontSize: 13, color: 'text.muted', lineHeight: 1.45, mt: 0.25 }}>
          {scope.description}
          {scope.sensitive && !notAllowed ? ' Only allow this if you trust this app with it.' : ''}
        </Typography>
        {notAllowed ? (
          <Typography sx={{ fontSize: 13, color: 'text.secondary', lineHeight: 1.45, mt: 0.5 }}>
            Not available: your account is not allowed to grant this permission.
          </Typography>
        ) : null}
      </Box>
    </Box>
  );
}

function NotFound() {
  return (
    <Frame>
      <Typography component="h1" sx={{ m: 0, mb: 1.5, fontSize: 22, fontWeight: 600 }}>
        This request has expired
      </Typography>
      <Typography sx={{ fontSize: 15, color: 'text.secondary', lineHeight: 1.55 }}>
        The connection request is unknown or no longer valid. Go back to the app that sent you here and start
        connecting again.
      </Typography>
    </Frame>
  );
}

/**
 * OAuth consent screen: an external client (such as Claude) asked to connect to Sparky, and the signed-in
 * user decides what to grant. The page is reached at /oauth/consent?req=<id> behind ProtectedRoute.
 */
function OAuthConsent() {
  const [params] = useSearchParams();
  const requestId = params.get('req') || '';
  const { user } = useAuth();
  const pending = usePendingOAuthRequest(requestId);
  const approve = useApproveOAuthRequest(requestId);
  const deny = useDenyOAuthRequest(requestId);

  const request = pending.data || null;
  const scopes = useMemo(() => (request && Array.isArray(request.scopes) ? request.scopes : []), [request]);
  const requiredNames = useMemo(
    () => scopes.filter((s) => s.required === true && s.allowed !== false).map((s) => s.name),
    [scopes]
  );
  const defaults = useMemo(
    () => scopes.filter((s) => (s.default || s.required === true) && s.allowed !== false).map((s) => s.name),
    [scopes]
  );
  const [picked, setPicked] = useState(null); // null until the user changes something
  // Required scopes are always granted, whatever else the user unticks.
  const ticked = useMemo(
    () => [...new Set([...requiredNames, ...(picked || defaults)])],
    [picked, defaults, requiredNames]
  );
  const [submitting, setSubmitting] = useState(null); // 'approve' | 'deny' | null
  const [submitError, setSubmitError] = useState(null);
  const [gone, setGone] = useState(false);
  const submittingRef = useRef(false); // blocks a second click before React re-renders

  useEffect(() => {
    setPicked(null);
  }, [requestId]);

  const toggle = (name) =>
    !requiredNames.includes(name) &&
    setPicked((prev) => {
      const current = prev || defaults;
      return current.includes(name) ? current.filter((n) => n !== name) : [...current, name];
    });

  const finish = async (kind, run) => {
    if (submittingRef.current) return;
    submittingRef.current = true;
    setSubmitting(kind);
    setSubmitError(null);
    try {
      const result = await run();
      if (!result || typeof result.redirect_url !== 'string' || !result.redirect_url) {
        throw new Error('The server did not say where to go next.');
      }
      // The page stays in its in-flight state: the browser is leaving.
      redirectTo(result.redirect_url);
    } catch (error) {
      submittingRef.current = false;
      setSubmitting(null);
      if (error && error.status === 404) setGone(true);
      else setSubmitError((error && error.message) || 'Something went wrong. Try again.');
    }
  };

  const onAllow = () => finish('approve', () => approve.mutateAsync({ scopes: ticked }));
  const onDeny = () => finish('deny', () => deny.mutateAsync());

  if (!requestId || gone || (pending.isError && pending.error && pending.error.status === 404)) {
    return <NotFound />;
  }

  if (request && request.expires_at && new Date(request.expires_at).getTime() <= Date.now() && !submitting) {
    return <NotFound />;
  }

  if (pending.isError) {
    return (
      <Frame>
        <Alert
          severity="error"
          sx={{ mb: 2 }}
          action={
            <Button color="inherit" size="small" onClick={() => pending.refetch()} disabled={pending.isFetching}>
              Retry
            </Button>
          }
        >
          {(pending.error && pending.error.message) || 'Could not load the connection request.'}
        </Alert>
      </Frame>
    );
  }

  if (!request) {
    return (
      <Frame>
        <Box
          role="status"
          aria-live="polite"
          sx={{ display: 'flex', alignItems: 'center', gap: 1.5, color: 'text.muted', fontSize: 15 }}
        >
          <CircularProgress size={20} />
          Loading connection request
        </Box>
      </Frame>
    );
  }

  const busy = Boolean(submitting);
  const account = (user && (user.username || user.email)) || 'your account';

  return (
    <Frame>
      <Typography component="h1" sx={{ m: 0, mb: 1, fontSize: 22, fontWeight: 600, lineHeight: 1.3 }}>
        {request.client_name} wants to connect
      </Typography>
      <Box
        data-testid="redirect-destination"
        sx={{
          mb: 1.5,
          px: 1.5,
          py: 1,
          border: 1,
          borderColor: 'warning.main',
          borderRadius: '10px',
          fontSize: 15,
          overflowWrap: 'anywhere',
        }}
      >
        Will send you to{' '}
        <Box component="strong" sx={{ fontFamily: 'fontFamilyMono', fontSize: 16 }}>
          {request.redirect_host}
        </Box>
      </Box>
      <Typography sx={{ fontSize: 14, color: 'text.muted', mb: 2.5, overflowWrap: 'anywhere' }}>
        Signed in as <strong>{account}</strong>. The name above is chosen by the app itself, so check the
        address it sends you to.
      </Typography>

      <Alert severity="warning" sx={{ mb: 2.5 }}>
        {request.client_name} registered itself with Sparky and is unverified. Sparky cannot confirm who runs it.
        Only continue if you started this connection.
      </Alert>

      <Box
        component="fieldset"
        disabled={busy}
        sx={{
          m: 0,
          p: 0,
          border: 1,
          borderColor: 'border.default',
          borderRadius: '14px',
          bgcolor: 'surface.paper',
          minWidth: 0,
        }}
      >
        <Typography component="legend" sx={{ px: 1.5, ml: 1, fontSize: 13, color: 'text.muted' }}>
          Allow {request.client_name} to
        </Typography>
        <Box component="ul" sx={{ m: 0, p: 0, pl: 0.5 }}>
          {scopes.map((scope) => (
            <ScopeRow
              key={scope.name}
              scope={scope}
              checked={ticked.includes(scope.name) && scope.allowed !== false}
              disabled={busy}
              onToggle={toggle}
            />
          ))}
        </Box>
      </Box>

      {submitError ? (
        <Alert severity="error" sx={{ mt: 2 }}>
          {submitError}
        </Alert>
      ) : null}

      <Box
        sx={{
          display: 'flex',
          flexDirection: { xs: 'column-reverse', sm: 'row' },
          justifyContent: 'flex-end',
          gap: 1.5,
          mt: 3,
        }}
      >
        <Button variant="outlined" onClick={onDeny} disabled={busy}>
          {submitting === 'deny' ? 'Denying' : 'Deny'}
        </Button>
        <Button
          variant="contained"
          onClick={onAllow}
          disabled={busy || ticked.length === 0}
          startIcon={submitting === 'approve' ? <CircularProgress size={16} color="inherit" /> : null}
        >
          {submitting === 'approve' ? 'Allowing' : 'Allow'}
        </Button>
      </Box>
      {ticked.length === 0 && !busy ? (
        <Typography sx={{ fontSize: 13, color: 'text.muted', mt: 1.5, textAlign: { sm: 'right' } }}>
          Tick at least one permission to allow, or deny the request.
        </Typography>
      ) : null}
      <Box role="status" aria-live="polite" sx={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0 0 0 0)' }}>
        {busy ? 'Working, you will be redirected shortly' : ''}
      </Box>
    </Frame>
  );
}

export default OAuthConsent;
