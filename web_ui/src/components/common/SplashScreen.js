import React from 'react';
import { Box, Typography, LinearProgress, CircularProgress } from '@mui/material';
import CheckCircleOutlineIcon from '@mui/icons-material/CheckCircleOutline';
import ErrorOutlineIcon from '@mui/icons-material/ErrorOutline';
import RadioButtonUncheckedIcon from '@mui/icons-material/RadioButtonUnchecked';
import SparkMark from './SparkMark';

const STATE_LABEL = {
  loaded: 'Ready',
  loading: 'Loading',
  error: 'Failed',
};

function StatusIcon({ status }) {
  if (status === 'loaded') {
    return <CheckCircleOutlineIcon aria-hidden="true" sx={{ fontSize: 18, color: 'success.main' }} />;
  }
  if (status === 'error') {
    return <ErrorOutlineIcon aria-hidden="true" sx={{ fontSize: 18, color: 'error.main' }} />;
  }
  if (status === 'loading') {
    return <CircularProgress size={16} thickness={5} aria-hidden="true" />;
  }
  return <RadioButtonUncheckedIcon aria-hidden="true" sx={{ fontSize: 18, color: 'text.muted' }} />;
}

function SplashScreen({ toolsLoading, totalTools }) {
  const loadedCount = toolsLoading.filter((t) => t.status === 'loaded').length;

  return (
    <Box
      sx={{
        position: 'fixed',
        inset: 0,
        zIndex: 9999,
        bgcolor: 'background.default',
        color: 'text.primary',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 4,
        px: 3,
        boxSizing: 'border-box',
      }}
    >
      <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2 }}>
        <Box
          sx={{
            display: 'flex',
            '@media (prefers-reduced-motion: no-preference)': {
              animation: 'sparkPulse 2.4s ease-in-out infinite',
            },
            '@keyframes sparkPulse': {
              '0%, 100%': { opacity: 1 },
              '50%': { opacity: 0.55 },
            },
          }}
        >
          <SparkMark size={40} />
        </Box>
        <Typography component="h1" sx={{ m: 0, fontSize: 20, fontWeight: 600, textAlign: 'center' }}>
          Getting your tools ready
        </Typography>
      </Box>

      <Box sx={{ width: '100%', maxWidth: 360, display: 'flex', flexDirection: 'column', gap: 1.25 }}>
        <LinearProgress
          variant={totalTools > 0 ? 'determinate' : 'indeterminate'}
          value={totalTools > 0 ? (loadedCount / totalTools) * 100 : 0}
          aria-label="Tools loaded"
        />
        <Typography
          role="status"
          aria-live="polite"
          sx={{ fontSize: 13, color: 'text.muted', textAlign: 'center' }}
        >
          {totalTools > 0 ? `${loadedCount} of ${totalTools} loaded` : 'Connecting'}
        </Typography>
      </Box>

      {toolsLoading.length > 0 && (
        <Box
          component="ul"
          sx={{
            listStyle: 'none',
            m: 0,
            p: 0,
            width: '100%',
            maxWidth: 360,
            maxHeight: '40vh',
            overflowY: 'auto',
          }}
        >
          {toolsLoading.map((tool, index) => (
            <Box
              component="li"
              key={tool.tool_name || index}
              sx={{ borderTop: 1, borderColor: 'border.default', py: 0.5 }}
            >
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, minHeight: 36 }}>
                <StatusIcon status={tool.status} />
                <Typography
                  component="span"
                  noWrap
                  sx={{
                    flex: 1,
                    minWidth: 0,
                    fontSize: 14,
                    color: tool.status === 'loaded' || tool.status === 'loading' ? 'text.primary' : 'text.secondary',
                  }}
                >
                  {tool.tool_name}
                </Typography>
                <Typography component="span" sx={{ fontSize: 13, color: 'text.muted' }}>
                  {STATE_LABEL[tool.status] || 'Waiting'}
                </Typography>
              </Box>
              {tool.message && tool.status === 'error' && (
                <Typography sx={{ fontSize: 12, color: 'text.muted', pl: 3.75, pb: 0.5 }}>
                  {tool.message}
                </Typography>
              )}
            </Box>
          ))}
        </Box>
      )}
    </Box>
  );
}

export default SplashScreen;
