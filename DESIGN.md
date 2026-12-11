---
name: Cafe Monitor
description: Local browser workspace for monitoring cafe tables and their cameras.
colors:
  primary: "#356f60"
  primary-hover: "#285b4e"
  rail: "#24483d"
  rail-text: "#c8d9d1"
  rail-hover: "#30594a"
  rail-current: "#3b6555"
  selected: "#e9f1ec"
  ink: "#253a31"
  muted: "#5b6c63"
  ground: "#f4f6f4"
  surface: "#fff"
  line: "#dce4de"
  video-stage: "#15251e"
  free: "#447521"
  free-bg: "#eff5e7"
  busy: "#a6473e"
  busy-bg: "#faeeeb"
  warn: "#8a5d16"
  warn-bg: "#fff3dc"
  offline: "#59685e"
  offline-bg: "#edf0ed"
typography:
  headline:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "1.8rem"
    fontWeight: 750
    lineHeight: 1.3
    letterSpacing: "-0.035em"
  title:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "1.125rem"
    fontWeight: 750
    lineHeight: 1.4
    letterSpacing: "-0.02em"
  body:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.6
  label:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 650
  button:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 650
    lineHeight: 1.4
  badge:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 600
    lineHeight: 1.4
  table-name:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "1.0625rem"
    fontWeight: 750
    lineHeight: 1.4
  table-timer:
    fontFamily: "Manrope, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 650
    fontFeature: '"tnum"'
rounded:
  badge: "5px"
  filter: "6px"
  field: "7px"
  control: "8px"
  row: "10px"
  panel: "14px"
  dialog: "16px"
spacing:
  control-gap: "8px"
  mobile-gutter: "16px"
  stacked-gap: "20px"
  workspace-gap: "26px"
  desktop-gutter: "32px"
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.surface}"
    typography: "{typography.button}"
    rounded: "{rounded.control}"
    padding: "10px 15px"
  button-primary-hover:
    backgroundColor: "{colors.primary-hover}"
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.button}"
    rounded: "{rounded.control}"
    padding: "10px 15px"
  button-quiet:
    backgroundColor: "transparent"
    textColor: "{colors.muted}"
    typography: "{typography.button}"
    rounded: "{rounded.control}"
    padding: "10px 15px"
  button-danger-quiet:
    backgroundColor: "transparent"
    textColor: "{colors.busy}"
    typography: "{typography.button}"
    rounded: "{rounded.control}"
    padding: "10px 15px"
  button-icon:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.muted}"
    rounded: "{rounded.control}"
    size: "42px"
  field:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.field}"
    padding: "9px 12px"
  filter-selected:
    backgroundColor: "{colors.selected}"
    textColor: "{colors.primary}"
    typography: "{typography.label}"
    rounded: "{rounded.filter}"
    padding: "7px 10px"
  nav-current:
    backgroundColor: "{colors.rail-current}"
    textColor: "{colors.surface}"
    rounded: "{rounded.control}"
    padding: "12px 14px"
  badge-free:
    backgroundColor: "{colors.free-bg}"
    textColor: "{colors.free}"
    typography: "{typography.badge}"
    rounded: "{rounded.badge}"
    padding: "3px 7px"
  badge-occupied:
    backgroundColor: "{colors.busy-bg}"
    textColor: "{colors.busy}"
    typography: "{typography.badge}"
    rounded: "{rounded.badge}"
    padding: "3px 7px"
  badge-review:
    backgroundColor: "{colors.warn-bg}"
    textColor: "{colors.warn}"
    typography: "{typography.badge}"
    rounded: "{rounded.badge}"
    padding: "3px 7px"
  badge-offline:
    backgroundColor: "{colors.offline-bg}"
    textColor: "{colors.offline}"
    typography: "{typography.badge}"
    rounded: "{rounded.badge}"
    padding: "3px 7px"
  camera-card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
  table-row-selected:
    backgroundColor: "{colors.selected}"
    textColor: "{colors.ink}"
    typography: "{typography.table-name}"
    rounded: "{rounded.row}"
    padding: "14px 12px"
  content-panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "26px"
---

# Design System: Cafe Monitor

## Overview

**Creative North Star: "Table-first monitoring"**

The workspace supports quick checks during cafe operations. A dark green navigation rail frames a light, compact interface. Table names and plain-language statuses carry the first read. The camera provides visual evidence for the selected table.

Fine dividers and quiet surfaces keep the changing information easy to spot. Color reinforces status and selection. Manrope, Indonesian labels, and steady numerals keep controls and readings legible across repeated checks.

**Key Characteristics**

- Dark green navigation and bordered white work surfaces.
- Short Indonesian status labels and tabular durations.
- Camera evidence associated with table selection.
- Compact controls and visible feedback for interrupted monitoring.

## Colors

### Primary

- **Action green** (`primary`, `primary-hover`) identifies primary actions, links, and focus outlines. The deeper shade is the hover state for solid buttons.
- **Rail green** (`rail`, `rail-hover`, `rail-current`) anchors navigation. Its lighter green fills distinguish hovered and current destinations.
- **Selected sage** (`selected`) fills selected table rows and active filters. A border reinforces selection in both patterns.

### Neutral

- **Green ink** (`ink`) carries headings and table names. **Muted green ink** (`muted`) carries supporting copy, field labels, and metadata.
- **Rail text** (`rail-text`) carries secondary copy and inactive links on the dark rail. Active navigation uses white.
- **Grey-green ground** (`ground`) sits behind **white surfaces** (`surface`). A pale green **line** (`line`) defines panels and divides rows.
- **Video green-black** (`video-stage`) frames the camera image and its placeholder.

### Status

- **Leaf green** (`free`, `free-bg`) marks `Kosong`. **Brick red** (`busy`, `busy-bg`) marks `Terisi` and carries destructive actions where relevant.
- **Amber** (`warn`, `warn-bg`) marks `Memeriksa` and `Belum yakin`. The two states share the palette and retain distinct labels.
- **Grey-green** (`offline`, `offline-bg`) marks `Tidak dipantau`. A paused camera also adds `Pemantauan dijeda` to the related rows and can show it over the feed.

**The Status Label Rule.** Pair status color with visible text. Keep confirmation, uncertainty, pause, and offline states distinct from an empty table.

## Typography

Manrope is loaded locally as a variable font with system UI and sans-serif fallbacks. Tight heading tracking and heavier names create hierarchy in a narrow column.

- **Headline:** The page heading uses the `headline` role and steps down to 1.5rem on mobile.
- **Title:** Section headings use the `title` role. Camera names and smaller headings use 1rem at weight 750.
- **Body:** Supporting text commonly uses the `body` role. Muted ink distinguishes supporting copy from operational readings.
- **Label:** Field labels, compact controls, and badge labels keep their respective weights. Desktop table names use `table-name` and step down to 1rem on narrower screens.

**The Tabular Numerals Rule.** Use tabular numerals for clocks, FPS, counts, elapsed durations, and numeric history fields when values update or align by column.

## Layout

The browser dashboard uses a 188px fixed rail and a padded work area on desktop. A wrapping summary strip sits above the workspace. The workspace pairs a 304px table pane with a flexible camera column. The 1720px breakpoint expands the table pane to 332px. At 1150px and below the rail narrows to 160px and the table pane to 266px. At 850px and below the rail becomes an 82px icon column and the table pane narrows to 245px.

At 650px and below the rail becomes a horizontal top bar. The workspace stacks the table pane, camera, and recent history in that order, with a 20px gap between the table pane and the camera column. The list has a 320px scroll limit. Compact rows have a 44px minimum height, and the badge and timer sit side by side. Ordinary row metadata is hidden while paused rows retain their note. The camera stage uses a 16:9 aspect ratio with a 180px minimum height. The full history table scrolls horizontally within its own region.

## Elevation & Depth

Work surfaces are flat and distinguished by color, one-pixel borders, and dividers. The zone editor modal and transient toast use soft shadows. The modal uses `0 24px 80px rgb(15 38 25 / .24)` against a `rgb(17 36 25 / .62)` backdrop. The toast uses `0 8px 32px rgb(19 42 27 / .18)`.

## Shapes

Panels use gently rounded corners. Controls use tighter corners, and rectangular badges use the smallest radius. The camera card clips the video and footer to the panel outline. Icon strokes have rounded caps and joins.

## Components

### Buttons and fields

- A solid green button marks the primary action. Secondary buttons use white and a light border. Quiet buttons use muted text, with brick red for danger. Standard buttons have a 42px minimum height. Inline camera controls can be smaller.
- Inputs and selects use white, a visible stroke, and a 42px minimum height. Keep a visible label with each field and an accessible name for icon-only controls, including those compacted at breakpoints.
- Interactive controls use a 3px action-green keyboard outline offset by 3px. Standard button and field color changes take 140ms. Reduced-motion preferences disable these transitions.

### Navigation and filters

- Navigation links combine line icons with text on desktop. Current and hover states use distinct green fills. Keep accessible names when the rail compacts to icons.
- Filters look like compact buttons. The active filter uses a sage fill, green border, and pressed state. Camera tabs use a white bordered active state.

### Table rows and status badges

- Table rows are grouped by camera. A bold table name sits opposite a small rectangular status badge and a tabular elapsed time. The selected row keeps a sage fill and border and exposes its pressed state.
- Selecting a row brings its camera into view and highlights the table polygon. The other camera keeps monitoring. The focus caption identifies the selected zone below the feed.

### Camera cards and history

- The camera header pairs the camera name with a text phase and shows FPS while live. The stage fits the uncropped image and shows state-specific placeholder text when no frame is available. A white dashed polygon and a light translucent fill identify the selected zone.
- Place mode and capture controls below the stage, followed by a quiet footer. Show recording and pause as text over the image when applicable.
- Recent sessions use simple divided rows. Full history uses a compact table with row dividers and right-aligned numeric columns.

## Do's and Don'ts

### Do

- **Do** keep Indonesian action labels short and use the same status text across comparable views.
- **Do** preserve the table list before the camera on mobile and keep the paused label visible in its compact row.
- **Do** use the matching camera frame and zone outline to support the selected table.

### Don't

- **Don't** use badge color alone to communicate occupancy or whether monitoring is available.
- **Don't** use elevation for routine work surfaces. Reserve visible shadows for transient layers.
- **Don't** fill camera placeholders with sample imagery. Use the actual feed or an explicit camera state.
