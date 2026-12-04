import { createTheme, alpha } from '@mui/material/styles';
import {
  palettes,
  ACCENTS,
  DEFAULT_ACCENT,
  radii,
  fonts,
  resolveAccent,
  cssVariables,
} from './tokens';

export { ACCENTS, resolveAccent };

/**
 * Resolve a themeMode setting ('system' | 'dark' | 'light') to 'dark' | 'light'.
 */
export function resolveMode(themeMode) {
  if (themeMode === 'dark' || themeMode === 'light') return themeMode;
  try {
    if (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) {
      return 'light';
    }
  } catch (e) {
    // fall through to dark
  }
  return 'dark';
}

/**
 * Build the MUI theme from tokens.
 * @param {{mode: 'dark'|'light', accent: string}} options
 */
export function createAppTheme({ mode = 'dark', accent = DEFAULT_ACCENT } = {}) {
  const m = mode === 'light' ? 'light' : 'dark';
  const t = palettes[m];
  const acc = resolveAccent(m, accent);
  // Soft ring for text fields and switches (their border / thumb already carries the state).
  const focusRing = `0 0 0 2px ${alpha(t.text, 0.3)}`;
  // Keyboard focus indicator (3:1+ against both surfaces): 2px solid text colour, 2px offset.
  const focusOutline = { outline: `2px solid ${t.text}`, outlineOffset: 2 };

  return createTheme({
    palette: {
      mode: m,
      primary: { main: acc.main, contrastText: acc.contrastText },
      secondary: { main: t.textMuted },
      background: { default: t.bg, paper: t.bgPaper },
      text: {
        primary: t.text,
        secondary: t.textSecondary,
        muted: t.textMuted,
        disabled: alpha(t.textMuted, 0.6),
      },
      divider: t.border,
      success: { main: t.success },
      error: { main: t.danger },
      warning: { main: t.warning },
      info: { main: t.textMuted },
      action: {
        hover: t.bgHover,
        selected: t.bgSelected,
        disabledBackground: t.bgSelected,
        disabled: alpha(t.textMuted, 0.6),
      },
      surface: {
        sidebar: t.bgSidebar,
        paper: t.bgPaper,
        raised: t.bgRaised,
        field: t.bgField,
        hover: t.bgHover,
        selected: t.bgSelected,
        code: t.bgCode,
        inlineCode: t.bgInlineCode,
      },
      border: { default: t.border, strong: t.borderStrong, field: t.borderField },
    },
    typography: {
      fontFamily: fonts.sans,
      fontFamilyMono: fonts.mono,
      h1: { fontWeight: 600, letterSpacing: '-0.02em' },
      h2: { fontWeight: 600, letterSpacing: '-0.02em' },
      h3: { fontWeight: 600, letterSpacing: '-0.02em' },
      h4: { fontSize: '1.75rem', fontWeight: 600, letterSpacing: '-0.02em' },
      h5: { fontSize: '1.375rem', fontWeight: 600, letterSpacing: '-0.015em' },
      h6: { fontSize: '1.0625rem', fontWeight: 600, letterSpacing: '-0.01em' },
      subtitle1: { fontWeight: 500 },
      subtitle2: { fontWeight: 500 },
      body1: { fontSize: '0.9375rem', lineHeight: 1.6 },
      body2: { fontSize: '0.875rem', lineHeight: 1.5 },
      caption: { fontSize: '0.75rem' },
      button: { fontSize: '0.875rem', fontWeight: 500, textTransform: 'none', letterSpacing: 0 },
    },
    shape: { borderRadius: radii.field },
    tokens: t,
    accent: acc,
    components: {
      MuiCssBaseline: {
        styleOverrides: {
          ':root': cssVariables(m, accent),
          html: { colorScheme: m },
          body: {
            backgroundColor: t.bg,
            color: t.text,
            scrollbarColor: `${t.borderStrong} transparent`,
            scrollbarWidth: 'thin',
          },
          '*::-webkit-scrollbar': { width: 8, height: 8 },
          '*::-webkit-scrollbar-track': { background: 'transparent' },
          '*::-webkit-scrollbar-thumb': {
            background: t.borderStrong,
            borderRadius: radii.pill,
            '&:hover': { background: t.textMuted },
          },
          '::selection': { background: alpha(t.text, 0.2) },
          a: { color: t.link },
          'code, kbd, pre, samp': { fontFamily: fonts.mono },
        },
      },
      // Every ButtonBase descendant (Button, IconButton, ListItemButton, MenuItem, Tab, Chip,
      // ToggleButton and raw ButtonBase) gets the same ring, only for keyboard focus.
      MuiButtonBase: {
        styleOverrides: {
          root: { '&.Mui-focusVisible': focusOutline },
        },
      },
      MuiButton: {
        defaultProps: { disableElevation: true },
        styleOverrides: {
          root: {
            borderRadius: radii.pill,
            minHeight: 44,
            padding: '8px 20px',
            textTransform: 'none',
            fontWeight: 500,
            '&.Mui-focusVisible': focusOutline,
          },
          sizeSmall: { minHeight: 36, padding: '4px 14px', fontSize: '0.8125rem' },
          sizeLarge: { minHeight: 52, padding: '10px 28px' },
          containedPrimary: {
            backgroundColor: acc.main,
            color: acc.contrastText,
            '&:hover': { backgroundColor: acc.main, filter: 'brightness(0.92)' },
            '&.Mui-disabled': { backgroundColor: t.bgSelected, color: t.textMuted },
          },
          outlined: {
            backgroundColor: 'transparent',
            borderColor: t.borderStrong,
            color: t.text,
            '&:hover': { backgroundColor: t.bgHover, borderColor: t.borderStrong },
          },
          text: {
            color: t.text,
            '&:hover': { backgroundColor: t.bgHover },
          },
          textError: {
            color: t.danger,
            '&:hover': { backgroundColor: alpha(t.danger, 0.1) },
          },
          outlinedError: {
            color: t.danger,
            borderColor: alpha(t.danger, 0.5),
            '&:hover': { backgroundColor: alpha(t.danger, 0.1), borderColor: t.danger },
          },
          containedError: {
            backgroundColor: t.danger,
            color: t.textOnDanger,
            '&:hover': { backgroundColor: t.danger, filter: 'brightness(0.92)' },
          },
        },
      },
      MuiIconButton: {
        styleOverrides: {
          root: {
            width: 44,
            height: 44,
            borderRadius: radii.field,
            color: t.textMuted,
            '&:hover': { backgroundColor: t.bgHover, color: t.text },
            '&.Mui-focusVisible': focusOutline,
          },
          sizeSmall: { width: 36, height: 36, padding: 6 },
        },
      },
      MuiPaper: {
        defaultProps: { elevation: 0 },
        styleOverrides: {
          root: { backgroundImage: 'none' },
          elevation: { boxShadow: 'none' },
        },
      },
      MuiDialog: {
        styleOverrides: {
          paper: {
            backgroundColor: t.bgPaper,
            backgroundImage: 'none',
            border: `1px solid ${t.border}`,
            borderRadius: radii.dialog,
            boxShadow: 'none',
          },
        },
      },
      MuiBackdrop: {
        styleOverrides: {
          root: { backgroundColor: t.bgBackdrop },
          invisible: { backgroundColor: 'transparent' },
        },
      },
      MuiDialogTitle: {
        styleOverrides: {
          root: { fontSize: '1.0625rem', fontWeight: 600, padding: '20px 24px' },
        },
      },
      MuiDialogContent: {
        styleOverrides: { root: { padding: '8px 24px 20px' } },
      },
      MuiDialogActions: {
        styleOverrides: { root: { padding: '16px 24px', gap: 8, '& > :not(style) ~ :not(style)': { marginLeft: 0 } } },
      },
      MuiPopover: {
        styleOverrides: {
          paper: {
            backgroundColor: t.bgPaper,
            border: `1px solid ${t.border}`,
            borderRadius: radii.card,
            boxShadow: 'none',
            minWidth: 200,
          },
        },
      },
      MuiMenu: {
        styleOverrides: {
          paper: {
            backgroundColor: t.bgPaper,
            border: `1px solid ${t.border}`,
            borderRadius: radii.card,
            boxShadow: 'none',
            minWidth: 200,
          },
          list: { padding: '6px 0' },
        },
      },
      MuiMenuItem: {
        styleOverrides: {
          root: {
            minHeight: 44,
            borderRadius: 8,
            margin: '2px 6px',
            fontSize: '0.875rem',
            '&:hover': { backgroundColor: t.bgHover },
            '&.Mui-focusVisible': { ...focusOutline, outlineOffset: -2, backgroundColor: t.bgHover },
            '&.Mui-selected': {
              backgroundColor: t.bgSelected,
              '&:hover': { backgroundColor: t.bgSelected },
            },
          },
        },
      },
      MuiOutlinedInput: {
        styleOverrides: {
          root: {
            backgroundColor: t.bgField,
            borderRadius: radii.field,
            minHeight: 44,
            '& .MuiOutlinedInput-notchedOutline': { borderColor: t.borderField, borderWidth: 1 },
            '&:hover .MuiOutlinedInput-notchedOutline': { borderColor: t.borderStrong },
            '&.Mui-focused': { boxShadow: focusRing },
            '&.Mui-focused .MuiOutlinedInput-notchedOutline': { borderColor: t.text, borderWidth: 1 },
            '&.Mui-error .MuiOutlinedInput-notchedOutline': { borderColor: t.danger },
            '&.Mui-disabled': { opacity: 0.6 },
          },
          input: {
            '&::placeholder': { color: t.textMuted, opacity: 1 },
          },
        },
      },
      MuiTextField: {
        defaultProps: { variant: 'outlined' },
      },
      MuiInputLabel: {
        styleOverrides: {
          root: {
            color: t.textMuted,
            '&.Mui-focused': { color: t.text },
            '&.Mui-error': { color: t.danger },
          },
        },
      },
      MuiFormHelperText: {
        styleOverrides: { root: { color: t.textMuted, marginLeft: 2 } },
      },
      MuiSelect: {
        styleOverrides: {
          icon: { color: t.textMuted },
        },
      },
      MuiSwitch: {
        styleOverrides: {
          root: { width: 44, height: 26, padding: 0, overflow: 'visible' },
          switchBase: {
            padding: 3,
            color: t.switchOffKnob,
            '&.Mui-checked': {
              transform: 'translateX(18px)',
              color: t.switchOnKnob,
              '& + .MuiSwitch-track': { backgroundColor: t.switchOnTrack, opacity: 1 },
            },
            '&.Mui-focusVisible': { outline: 'none' },
            '&.Mui-focusVisible + .MuiSwitch-track': focusOutline,
            '&.Mui-disabled': { opacity: 0.5 },
            '&.Mui-disabled + .MuiSwitch-track': { opacity: 0.5 },
          },
          // MUI's invisible input is 300% wide at left:-100%. With the root's overflow visible (needed for
          // the focus outline) it sticks out to the right and gives scroll panes a horizontal scrollbar.
          input: { left: 0, width: '100%' },
          thumb: { width: 20, height: 20, boxShadow: 'none' },
          track: { borderRadius: radii.pill, backgroundColor: t.switchOffTrack, opacity: 1 },
        },
      },
      MuiTabs: {
        styleOverrides: {
          root: { minHeight: 44 },
          indicator: { backgroundColor: t.text, height: 2 },
        },
      },
      MuiTab: {
        styleOverrides: {
          root: {
            minHeight: 44,
            textTransform: 'none',
            fontSize: '0.875rem',
            fontWeight: 500,
            color: t.textMuted,
            '&.Mui-selected': { color: t.text },
            '&.Mui-focusVisible': { ...focusOutline, outlineOffset: -2 },
          },
        },
      },
      MuiChip: {
        styleOverrides: {
          root: {
            borderRadius: radii.pill,
            border: `1px solid ${t.border}`,
            backgroundColor: 'transparent',
            color: t.textSecondary,
            fontSize: '0.8125rem',
            height: 36,
            '&.Mui-focusVisible': { ...focusOutline, backgroundColor: t.bgHover },
          },
          sizeSmall: { height: 28 },
          label: { paddingLeft: 12, paddingRight: 12 },
        },
      },
      MuiTooltip: {
        styleOverrides: {
          tooltip: {
            backgroundColor: t.tooltipBg,
            color: t.tooltipText,
            fontSize: '0.75rem',
            borderRadius: 8,
            padding: '6px 10px',
          },
          arrow: { color: t.tooltipBg },
        },
      },
      MuiListItemButton: {
        styleOverrides: {
          root: {
            borderRadius: radii.field,
            minHeight: 40,
            '&:hover': { backgroundColor: t.bgHover },
            '&.Mui-focusVisible': { ...focusOutline, outlineOffset: -2, backgroundColor: t.bgHover },
            '&.Mui-selected': {
              backgroundColor: t.bgSelected,
              '&:hover': { backgroundColor: t.bgSelected },
            },
          },
        },
      },
      MuiDivider: {
        styleOverrides: { root: { borderColor: t.border } },
      },
      MuiAppBar: {
        defaultProps: { elevation: 0, color: 'default' },
        styleOverrides: {
          root: { backgroundColor: t.bg, color: t.text, backgroundImage: 'none', boxShadow: 'none' },
        },
      },
      MuiDrawer: {
        styleOverrides: {
          paper: {
            backgroundColor: t.bgSidebar,
            backgroundImage: 'none',
            borderRight: `1px solid ${t.border}`,
          },
        },
      },
      MuiLinearProgress: {
        styleOverrides: {
          root: { height: 4, borderRadius: radii.pill, backgroundColor: t.bgSelected },
          bar: { borderRadius: radii.pill, backgroundColor: t.text },
        },
      },
      MuiCircularProgress: {
        defaultProps: { color: 'inherit' },
        styleOverrides: { root: { color: t.textMuted } },
      },
      MuiAlert: {
        styleOverrides: {
          root: { borderRadius: radii.card, color: t.text, backgroundImage: 'none' },
          standardSuccess: { backgroundColor: alpha(t.success, 0.1), border: `1px solid ${alpha(t.success, 0.35)}`, '& .MuiAlert-icon': { color: t.success } },
          standardError: { backgroundColor: alpha(t.danger, 0.1), border: `1px solid ${alpha(t.danger, 0.35)}`, '& .MuiAlert-icon': { color: t.danger } },
          standardWarning: { backgroundColor: alpha(t.warning, 0.1), border: `1px solid ${alpha(t.warning, 0.35)}`, '& .MuiAlert-icon': { color: t.warning } },
          standardInfo: { backgroundColor: t.bgHover, border: `1px solid ${t.border}`, '& .MuiAlert-icon': { color: t.textMuted } },
          outlinedSuccess: { color: t.text, borderColor: alpha(t.success, 0.5), '& .MuiAlert-icon': { color: t.success } },
          outlinedError: { color: t.text, borderColor: alpha(t.danger, 0.5), '& .MuiAlert-icon': { color: t.danger } },
          outlinedWarning: { color: t.text, borderColor: alpha(t.warning, 0.5), '& .MuiAlert-icon': { color: t.warning } },
          outlinedInfo: { color: t.text, borderColor: t.borderStrong, '& .MuiAlert-icon': { color: t.textMuted } },
          filledSuccess: { backgroundColor: alpha(t.success, 0.14), color: t.text, border: `1px solid ${alpha(t.success, 0.5)}` },
          filledError: { backgroundColor: alpha(t.danger, 0.14), color: t.text, border: `1px solid ${alpha(t.danger, 0.5)}` },
          filledWarning: { backgroundColor: alpha(t.warning, 0.14), color: t.text, border: `1px solid ${alpha(t.warning, 0.5)}` },
          filledInfo: { backgroundColor: t.bgHover, color: t.text, border: `1px solid ${t.borderStrong}` },
        },
      },
      MuiTableCell: {
        styleOverrides: {
          root: { fontSize: '0.875rem', borderBottom: `1px solid ${t.border}` },
          head: { fontSize: '0.75rem', fontWeight: 500, color: t.textMuted },
        },
      },
      MuiTableRow: {
        styleOverrides: { root: { '&.MuiTableRow-hover:hover': { backgroundColor: t.bgHover } } },
      },
      MuiAvatar: {
        styleOverrides: {
          root: { backgroundColor: t.bgSelected, color: t.text, fontSize: '0.8125rem', fontWeight: 600 },
        },
      },
      MuiLink: {
        defaultProps: { underline: 'hover' },
        styleOverrides: { root: { color: t.link } },
      },
    },
  });
}
