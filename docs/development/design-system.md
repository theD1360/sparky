# Design system

This page documents the web UI's design tokens, theming rules and component conventions.

Single source of truth: `src/styles/tokens.js`. The MUI theme is built in `src/styles/themes.js`
(`createAppTheme({ mode, accent })`); `src/styles/useAppTheme.js` owns the live appearance state.

## Principles
- Neutral greys. ONE accent, reserved for the logo mark and the single primary action in a view.
- No gradients, glows or shadows on flat surfaces. Surfaces are separated by 1px borders.
- Inter for UI, JetBrains Mono for code. Sentence case everywhere ("New chat", not "New Chat").
- Radii: dialogs 20px, cards 14px, fields 10px, pills 999px.
- Controls are at least 44px tall (36px for compact chips / `size="small"`).

## Tokens

| Token | Dark | Light | CSS variable |
|---|---|---|---|
| bg | #181818 | #fafaf9 | --sp-bg |
| bgSidebar | #121212 | #f3f3f1 | --sp-bg-sidebar |
| bgPaper | #1c1c1c | #ffffff | --sp-bg-paper |
| bgRaised | #222222 | #ffffff | --sp-bg-raised |
| bgField | #181818 | #ffffff | --sp-bg-field |
| bgHover | #232323 | #eeeeec | --sp-bg-hover |
| bgSelected | #262626 | #e6e6e3 | --sp-bg-selected |
| bgCode | #121212 | #f3f3f1 | --sp-bg-code |
| bgInlineCode | #262626 | #ececea | --sp-bg-inline-code |
| bgBackdrop | rgba(0,0,0,0.6) | rgba(0,0,0,0.4) | --sp-bg-backdrop |
| border | #2a2a2a | #e2e2df | --sp-border |
| borderStrong | #353535 | #cfcfca | --sp-border-strong |
| borderField | #303030 | #d6d6d2 | --sp-border-field |
| text | #ececea | #1a1a1a | --sp-text |
| textSecondary | #d4d4d1 | #3d3d3a | --sp-text-secondary |
| textMuted | #a3a3a0 | #62625e | --sp-text-muted |
| textOnAccent | #181818 | #181818 | --sp-text-on-accent |
| textOnDanger | #181818 | #ffffff | --sp-text-on-danger |
| link | #e8e8e6 | #1a1a1a | --sp-link |
| success | #4ade80 | #15803d | --sp-success |
| danger | #f87171 | #dc2626 | --sp-danger |
| warning | #f5b83d | #b45309 | --sp-warning |
| switchOnTrack / switchOnKnob | #ececea / #181818 | #1a1a1a / #ffffff | --sp-switch-on-track / --sp-switch-on-knob |
| switchOffTrack / switchOffKnob | #353535 / #a3a3a0 | #8f8f8a / #ffffff | --sp-switch-off-track / --sp-switch-off-knob |
| tooltipBg / tooltipText | #2e2e2e / #ececea | #1a1a1a / #fafaf9 | --sp-tooltip-bg / --sp-tooltip-text |
| brainDomain / brainPersona / brainSelf | #7aa2ff / #c084fc / #2dd4bf | #2f5fd0 / #8e3fd1 / #0f766e | --sp-brain-domain / --sp-brain-persona / --sp-brain-self |
| brainEpisode | #fb923c | #c2410c | --sp-brain-episode (conversation episodes on the Brain map) |

Text on a `contained` `color="error"` button uses `textOnDanger` (4.5:1 against `danger`, checked in `tokens.test.js`).

Also defined: `--sp-accent`, `--sp-on-accent` (resolved accent pair), `--sp-font-sans`, `--sp-font-mono`,
`--sp-radius-dialog` (20px), `--sp-radius-card` (14px), `--sp-radius-field` (10px), `--sp-radius-pill` (999px).
They are injected on `:root` by `MuiCssBaseline`, so they follow the live mode and accent.

Accents (`ACCENTS`): spark #f5b83d (default), mono #ececea, blue #7aa2ff, green #4ade80,
purple #c084fc.
`resolveAccent(mode, accentId)` returns `{ main, contrastText }`. In light mode `mono` resolves to
#1a1a1a with #ffffff text; every other accent keeps #181818 text.

## Using it from React
- `theme.tokens`: raw token object for the current mode. `theme.accent`: `{ main, contrastText }`.
- `theme.palette.primary` is the accent. `theme.palette.background.default|paper`,
  `text.primary|secondary|muted`, `divider`, `success|error|warning.main`.
- `theme.palette.surface.{sidebar, paper, raised, field, hover, selected, code, inlineCode}`
- `theme.palette.border.{default, strong, field}`
- `theme.typography.fontFamilyMono` for code.
- In `sx`: `bgcolor: 'surface.raised'`, `borderColor: 'border.default'`, `color: 'text.muted'` all resolve.
- In plain CSS: `background: var(--sp-bg-raised); border: 1px solid var(--sp-border);`.

Appearance state lives in `localStorage.sparky_settings` as `themeMode` (`'system' | 'dark' | 'light'`,
default `'system'`) and `accent` (default `'spark'`). Root `useAppTheme()` returns
`{ theme, themeMode, accent, onAppearanceChange }`; `onAppearanceChange({ themeMode?, accent? })` is passed
through `App` to `SettingsModal`, which also persists via `useSettings().updateSettings`.

## Component defaults you get for free
- Button: pill, min-height 44 (small 36), no elevation. `contained` + `color="primary"` = accent (use once
  per view). `outlined` = transparent, strong border. `text` = neutral. `color="error"` gives a danger look.
- IconButton: 44px (small 36), 10px radius, muted colour, hover `bgHover`.
- Switch: neutral 44x26 pill from the switch tokens (never the accent).
- Dialog: `bgPaper`, 1px border, 20px radius, no shadow; title 17px/600; actions padded 16px 24px with 8px gap.
- Menu/Popover: `bgPaper`, border, 14px radius, min-width 200; MenuItem 44px, 8px radius.
- TextField/OutlinedInput: `bgField`, 10px radius, `borderField`; hover `borderStrong`; focus 1px `text`
  border plus a 2px ring at 30% `text` (never the accent).
- Tabs 44px with a `text` indicator; Chip pill with border; Tooltip 12px; LinearProgress 4px; Alert flat tinted.

## Keyboard focus
- Every ButtonBase descendant (Button, IconButton, ListItemButton, MenuItem, Tab, Chip, ToggleButton) shows a
  2px solid `text.primary` outline with a 2px offset, for keyboard focus only (`.Mui-focusVisible` /
  `:focus-visible`; never on mouse click). It is defined once as `focusOutline` in `themes.js`.
- Rows inside a clipping container (sidebar rows, tool group cards, tabs, menu items) use a -2px offset so the
  ring is not cut off.
- Switch: the ring is drawn on the track.
- Text fields keep their own treatment (focus border + soft ring, see above). The composer container
  changes its border to `text.muted` on `:focus-within`.
- Do not remove outlines in component styles; override only the offset.

## Shared components and helpers
- `SparkMark` (`src/components/common/SparkMark.js`): the logo mark. Accent colour in dark mode, `text.primary`
  in light mode (the accent is too faint as a thin stroke on a light page). Decorative unless given `title`.
  The "speaking" icon in `SpeechOutput` follows the same rule.
- `ConfirmDialog` (`src/components/common/ConfirmDialog.js`): replaces `window.confirm`. Props: `open`, `title`,
  `message`, `confirmLabel`, `cancelLabel`, `destructive`, `busy`, `onConfirm`, `onClose`. Destructive confirms
  render as a red text button (`color="error"`), otherwise as the primary button.
- `announce(message)` (`src/components/chat/announce.js`): announces a short message through one shared,
  visually hidden polite live region (`role="status"`, `aria-live="polite"`). Use it instead of per-control
  status spans.

## Server state
Stored server resources (chats, models, MCP servers, admin tables, the account) are cached with TanStack Query
and refreshed by server `resource_event` frames. See [Web UI server state](web-ui-server-state.md).

## Literal colours
`src/styles/tokens.js` is the only place colour values may live, with one exception: `public/spark.svg`
(the favicon / notification icon), which is a static file and cannot read tokens.

## Rules
1. Accent only for the logo mark and one primary action per view.
2. Never hard-code a hex in a component (the only literals outside `tokens.js` are in `public/spark.svg`): use `theme.palette.*` in `sx` or `var(--sp-*)` in CSS.
3. Icon-only buttons need `aria-label`.
4. Sentence case for all UI text.
5. Minimum control height 44px (36px compact); text pairs must keep 4.5:1 contrast.
