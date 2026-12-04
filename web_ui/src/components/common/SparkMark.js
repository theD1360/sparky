import React from 'react';
import { useTheme } from '@mui/material/styles';

/**
 * The Sparky logo mark (a spark / lightning bolt).
 *
 * Uses the accent in dark mode. In light mode the accent has too little
 * contrast as a thin stroke on the page, so the mark uses the text colour.
 * Decorative by default; pass `title` to expose it to assistive tech.
 */
function SparkMark({ size = 22, title, color, style }) {
  const theme = useTheme();
  const stroke =
    color ||
    (theme.palette.mode === 'dark' ? theme.palette.primary.main : theme.palette.text.primary);
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke={stroke}
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      style={{ flexShrink: 0, ...style }}
      {...(title ? { role: 'img', 'aria-label': title } : { 'aria-hidden': true })}
    >
      <path d="M13 2 4 14h7l-1 8 9-12h-7z" />
    </svg>
  );
}

export default SparkMark;
