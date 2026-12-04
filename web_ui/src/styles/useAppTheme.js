import { useEffect, useMemo, useState, useCallback } from 'react';
import { createAppTheme, resolveMode } from './themes';
import { DEFAULT_ACCENT, ACCENTS, palettes } from './tokens';
import { readStoredAppearance } from '../hooks/useSettings';

const SCHEME_QUERY = '(prefers-color-scheme: dark)';

/**
 * Owns the app's appearance state (themeMode + accent) and returns the MUI theme.
 * Re-renders when settings change (via onAppearanceChange or another tab's
 * localStorage write) and when the OS colour scheme changes while in 'system'.
 *
 * @returns {{theme: object, themeMode: string, accent: string,
 *   onAppearanceChange: (next: {themeMode?: string, accent?: string}) => void}}
 */
export function useAppTheme() {
  const [appearance, setAppearance] = useState(readStoredAppearance);
  const [osMode, setOsMode] = useState(() => resolveMode('system'));

  useEffect(() => {
    const onStorage = (e) => {
      if (e.key === 'sparky_settings') setAppearance(readStoredAppearance());
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, []);

  useEffect(() => {
    if (!window.matchMedia) return undefined;
    const mq = window.matchMedia(SCHEME_QUERY);
    const onChange = () => setOsMode(resolveMode('system'));
    if (mq.addEventListener) mq.addEventListener('change', onChange);
    else if (mq.addListener) mq.addListener(onChange);
    return () => {
      if (mq.removeEventListener) mq.removeEventListener('change', onChange);
      else if (mq.removeListener) mq.removeListener(onChange);
    };
  }, []);

  const onAppearanceChange = useCallback((next = {}) => {
    setAppearance((prev) => {
      const merged = { ...prev };
      if (['system', 'dark', 'light'].includes(next.themeMode)) merged.themeMode = next.themeMode;
      if (ACCENTS.some((a) => a.id === next.accent)) merged.accent = next.accent;
      return merged;
    });
  }, []);

  const mode = appearance.themeMode === 'system' ? osMode : appearance.themeMode;
  const accent = appearance.accent || DEFAULT_ACCENT;
  const theme = useMemo(() => createAppTheme({ mode, accent }), [mode, accent]);

  // Keep the browser chrome colour in step with the page background.
  useEffect(() => {
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', palettes[mode].bg);
  }, [mode]);

  return { theme, themeMode: appearance.themeMode, accent, onAppearanceChange };
}

export default useAppTheme;
