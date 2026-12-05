/**
 * Design tokens: the single source of truth for colour, radii and fonts.
 * See docs/DESIGN_SYSTEM.md. This is the only place hex values may live.
 */

export const palettes = {
  dark: {
    bg: '#181818',
    bgSidebar: '#121212',
    bgPaper: '#1c1c1c',
    bgRaised: '#222222',
    bgField: '#181818',
    bgHover: '#232323',
    bgSelected: '#262626',
    bgCode: '#121212',
    bgInlineCode: '#262626',
    bgBackdrop: 'rgba(0,0,0,0.6)',
    border: '#2a2a2a',
    borderStrong: '#353535',
    borderField: '#303030',
    text: '#ececea',
    textSecondary: '#d4d4d1',
    textMuted: '#a3a3a0',
    textOnAccent: '#181818',
    textOnDanger: '#181818',
    link: '#e8e8e6',
    success: '#4ade80',
    danger: '#f87171',
    warning: '#f5b83d',
    switchOnTrack: '#ececea',
    switchOnKnob: '#181818',
    switchOffTrack: '#353535',
    switchOffKnob: '#a3a3a0',
    tooltipBg: '#2e2e2e',
    tooltipText: '#ececea',
    brainDomain: '#7aa2ff',
    brainPersona: '#c084fc',
    brainSelf: '#2dd4bf',
    brainEpisode: '#fb923c',
    brainEntity: '#f472b6',
  },
  light: {
    bg: '#fafaf9',
    bgSidebar: '#f3f3f1',
    bgPaper: '#ffffff',
    bgRaised: '#ffffff',
    bgField: '#ffffff',
    bgHover: '#eeeeec',
    bgSelected: '#e6e6e3',
    bgCode: '#f3f3f1',
    bgInlineCode: '#ececea',
    bgBackdrop: 'rgba(0,0,0,0.4)',
    border: '#e2e2df',
    borderStrong: '#cfcfca',
    borderField: '#d6d6d2',
    text: '#1a1a1a',
    textSecondary: '#3d3d3a',
    textMuted: '#62625e',
    textOnAccent: '#181818',
    textOnDanger: '#ffffff',
    link: '#1a1a1a',
    success: '#15803d',
    danger: '#dc2626',
    warning: '#b45309',
    switchOnTrack: '#1a1a1a',
    switchOnKnob: '#ffffff',
    switchOffTrack: '#8f8f8a',
    switchOffKnob: '#ffffff',
    tooltipBg: '#1a1a1a',
    tooltipText: '#fafaf9',
    brainDomain: '#2f5fd0',
    brainPersona: '#8e3fd1',
    brainSelf: '#0f766e',
    brainEpisode: '#c2410c',
    brainEntity: '#be185d',
  },
};

export const ACCENTS = [
  { id: 'spark', label: 'Spark', value: '#f5b83d' },
  { id: 'mono', label: 'Mono', value: '#ececea' },
  { id: 'blue', label: 'Blue', value: '#7aa2ff' },
  { id: 'green', label: 'Green', value: '#4ade80' },
  { id: 'purple', label: 'Purple', value: '#c084fc' },
];

export const DEFAULT_ACCENT = 'spark';

export const radii = {
  dialog: 20,
  card: 14,
  field: 10,
  pill: 999,
};

export const fonts = {
  sans: 'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif',
  mono: '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
};

/**
 * Resolve an accent id to the colour pair used for primary actions.
 * In light mode "mono" flips to near-black so it stays visible on white.
 * @returns {{main: string, contrastText: string}}
 */
export function resolveAccent(mode, accentId) {
  const p = palettes[mode] || palettes.dark;
  const accent = ACCENTS.find((a) => a.id === accentId) || ACCENTS[0];
  if (accent.id === 'mono' && mode === 'light') {
    return { main: p.text, contrastText: '#ffffff' };
  }
  return { main: accent.value, contrastText: p.textOnAccent };
}

const kebab = (s) => s.replace(/([A-Z])/g, '-$1').toLowerCase();

/** CSS custom properties (--sp-*) for :root. */
export function cssVariables(mode, accent) {
  const p = palettes[mode] || palettes.dark;
  const vars = {};
  Object.keys(p).forEach((key) => {
    vars[`--sp-${kebab(key)}`] = p[key];
  });
  const a = resolveAccent(mode, accent);
  vars['--sp-accent'] = a.main;
  vars['--sp-on-accent'] = a.contrastText;
  vars['--sp-font-sans'] = fonts.sans;
  vars['--sp-font-mono'] = fonts.mono;
  vars['--sp-radius-dialog'] = `${radii.dialog}px`;
  vars['--sp-radius-card'] = `${radii.card}px`;
  vars['--sp-radius-field'] = `${radii.field}px`;
  vars['--sp-radius-pill'] = `${radii.pill}px`;
  return vars;
}
