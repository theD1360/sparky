import { keyframes } from '@mui/material/styles';

/** Pulse used by the three typing dots and the connection status dot. Defined once. */
export const dotPulse = keyframes`
  0%, 80%, 100% { opacity: 0.3; transform: scale(0.8); }
  40% { opacity: 1; transform: scale(1); }
`;

/** Shared `sx` fragment: animation that is switched off for reduced-motion users. */
export const pulseSx = (delay = '0s') => ({
  animation: `${dotPulse} 1.4s ease-in-out ${delay} infinite`,
  '@media (prefers-reduced-motion: reduce)': { animation: 'none', opacity: 0.7 },
});
