---
name: css-conventions
description: CSS custom properties, design tokens, utility classes, focus styles, and animation patterns in styles.css
metadata:
  type: project
---

## CSS custom properties (`:root`)
All design tokens are defined in `:root` in `styles.css`:
- `--color-bg` `#0d0d0d` — page background
- `--color-surface` `#1c1c1c` — panel/card surfaces
- `--color-border` `#333` — subtle borders
- `--color-border-mid` `#444` — mid-weight borders
- `--color-border-dim` `#555` — button borders, muted text
- `--color-text` `#f0f0f0` — primary text
- `--color-text-dim` `#aaa` — mystery card `?`, player name on non-current chip
- `--color-text-muted` `#777` — config/chart labels
- `--color-accent` `#b4ff00` — lime; START/REVEAL button bg, score pips (filled), WIN card bg, player chip border (current), drop-zone drag-over indicator
- `--color-pink` `#f0187a` — logo accent, hero headline
- `--color-error` `#ff3b3b` — wrong-popup border, wrong card border
- `--color-error-text` `#ff6b6b` — inline error message text
- `--color-card-bg` `#e9e5dc` — staging card and pending-card background (cream)
- `--color-card-border` `#b0a898` — staging/pending card border
- `--radius-pill` `50px` — buttons
- `--radius-card` `20px` — timeline cards, current-card, wrong-popup-card
- `--radius-panel` `12px` — config-panel, metric-card, chart-card, filter-bar

## Raw hex that intentionally remains (not design tokens)
- `#f5e6d3` — `.hero-top` warm cream, used once
- `#111` — near-black foreground on bright surfaces (START btn text, WIN card text); kept raw for readability
- `#c0392b` — wrong-card background; intentional off-token red
- `.placed-card-0` through `.placed-card-9` — ten explicit neon colors for timeline cards

## Shared utility classes
- `.hidden` — `display: none !important`, toggled by JS for all visibility
- `.sr-only` — visually hidden but available to screen readers (positioned off-screen, 1×1px clip)
- `.score-label` and `.topbar-label` — share one selector block (0.65rem, 700, 0.18em, `--color-border-dim`, uppercase)

## Focus styles
- `button:focus-visible` — lime outline 2px offset 3px (global; respects keyboard-only focus)
- `#btn-analytics:focus-visible` — same lime outline (link styled as button)
- `#device-select:focus` — lime border + rgba box-shadow, no default outline
- `#win-score-select:focus`, `#player-count-select:focus` — lime box-shadow, no default outline
- `#player-names-config input:focus` — lime `border-bottom-color`, no default outline

## Animations
- `shake`, `fade-out`, `pop-in`, `fade-in` — wrong-card, win screen, placed-card entrance
- `prefers-reduced-motion` block at end of file collapses all durations to 0.01ms
- `.pending-card.is-draggable.dragging` — opacity 0.4, cursor grabbing (CSS only, no JS)

## Known remaining raw-hex one-offs (acceptable)
- Hover border overrides: `#777` — fine as one-off interaction state
- `#2e2e2e`, `#3a3a3a` — refresh-devices button; narrow context
- `.genre-dropdown-actions button:hover` — rgba background; intentional
- Scrollbar thumb: `#444` — browser-specific, narrow
- `.genre-dropdown-actions border-bottom: #333` — redundant with var but in analytics inline script
