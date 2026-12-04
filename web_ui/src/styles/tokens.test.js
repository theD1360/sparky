import { palettes, ACCENTS, resolveAccent, cssVariables } from './tokens';

const toLinear = (c) => {
  const v = c / 255;
  return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
};

const luminance = (hex) => {
  const h = hex.replace('#', '');
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  return 0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(b);
};

/** WCAG 2.x contrast ratio between two #rrggbb colours. */
export const contrast = (a, b) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};

const SURFACES = ['bg', 'bgSidebar', 'bgPaper', 'bgRaised', 'bgField', 'bgHover', 'bgSelected', 'bgCode', 'bgInlineCode'];
const TEXTS = ['text', 'textSecondary', 'textMuted'];

describe('contrast helper', () => {
  test('matches known WCAG values', () => {
    expect(contrast('#000000', '#ffffff')).toBeCloseTo(21, 1);
    expect(contrast('#ffffff', '#ffffff')).toBeCloseTo(1, 5);
  });
});

describe('palettes', () => {
  test('dark and light define exactly the same keys', () => {
    expect(Object.keys(palettes.light).sort()).toEqual(Object.keys(palettes.dark).sort());
  });

  test.each(['dark', 'light'])('%s: text tokens are readable (>= 4.5:1) on every surface', (mode) => {
    const p = palettes[mode];
    SURFACES.forEach((surface) => {
      TEXTS.forEach((text) => {
        expect({ mode, surface, text, ratio: contrast(p[text], p[surface]) >= 4.5 }).toEqual({
          mode,
          surface,
          text,
          ratio: true,
        });
      });
    });
  });

  test.each(['dark', 'light'])('%s: error button text is readable on the danger fill', (mode) => {
    expect(contrast(palettes[mode].textOnDanger, palettes[mode].danger)).toBeGreaterThanOrEqual(4.5);
  });
});

describe('resolveAccent', () => {
  test.each(['dark', 'light'])('%s: every accent has readable contrastText on main', (mode) => {
    ACCENTS.forEach((accent) => {
      const { main, contrastText } = resolveAccent(mode, accent.id);
      expect({ accent: accent.id, ok: contrast(contrastText, main) >= 4.5 }).toEqual({ accent: accent.id, ok: true });
    });
  });

  test('mono flips to the text colour in light mode so it stays visible', () => {
    expect(resolveAccent('light', 'mono').main).toBe(palettes.light.text);
    expect(resolveAccent('dark', 'mono').main).toBe(ACCENTS.find((a) => a.id === 'mono').value);
  });

  test('unknown accent falls back to the default', () => {
    expect(resolveAccent('dark', 'nope').main).toBe(ACCENTS[0].value);
  });
});

describe('cssVariables', () => {
  test('exposes kebab-case tokens and the resolved accent', () => {
    const vars = cssVariables('dark', 'blue');
    expect(vars['--sp-bg-sidebar']).toBe(palettes.dark.bgSidebar);
    expect(vars['--sp-accent']).toBe(resolveAccent('dark', 'blue').main);
  });
});
