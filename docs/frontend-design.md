# Frontend Design &amp; UX

## Problem

By RC.2 the product worked, but it still looked and felt like a prototype:

- standard selects and long text blocks;
- a grey "no photo available" placeholder on every card;
- one narrow column on every screen size;
- swipe buttons that fell below the fold on laptops.

The redesign for RC.3 had to reach the quality of a commercial app under five constraints:

1. No backend, algorithm or data changes.
2. Every existing feature and warning kept.
3. No framework or build step.
4. The teammate's original prototype left intact.
5. Accepted on real devices before going live.

## Design decisions

| Decision | Reason |
|---|---|
| Editorial visual language (warm white `#faf8f4`, ink `#1a1814`, one vermilion accent `#c0361b`, serif headings) with a utility information structure | Distinctive yet calm; content-first cards that scan quickly |
| Text-only restaurant cards and no stock photos | No licensed photos exist; fake imagery would mislead |
| Three radii (4/8/12 px); a shadow only on the swipe card; no nested cards | Restraint keeps hierarchy clear |
| Separate phone and desktop layouts (< 768, 768–1023, ≥ 1024 px) | Phones keep the primary action under the thumb; desktops use two columns and keep the swipe buttons above the fold |
| Natural-language reasons in production; numeric scores only in developer mode | Users need the *why*, not internal numbers |
| Vanilla JS and CSS custom properties | The existing app had no build step; the redesign stayed that way |

## Implementation

- **Design system** ([`frontend/design-system.css`](../frontend/design-system.css)):
  - tokens for colour, type scale, 4 px spacing, radii and motion;
  - a 24 px line-icon set drawn with CSS masks and inline SVG data URIs;
  - buttons, segmented controls, chips, sliders, toasts and skeletons.
  - The legal pages use the same stylesheet.
- **Swipe physics** ([`frontend/app.js`](../frontend/app.js)):
  - Pointer Events with an **axis lock**. A gesture that starts mostly vertical is handed back to page
    scrolling, so phones never confuse scrolling with swiping (`touch-action: pan-y`).
  - A swipe commits past 85 px, or on a flick faster than 0.6 px/ms that has moved at least 32 px.
  - During the drag, rotation, the like/pass stamps and the next card moving forward are driven by
    CSS variables (`--pull`, `--like`, `--pass`). JavaScript only updates numbers.
  - An unfinished drag springs back with an overshoot curve. A committed card flies out in 260 ms and
    is marked `aria-hidden` immediately.
- **Viewport-aware deck height**: `clamp(…, 100svh − offset, …)`, so the buttons stay visible with
  Safari's toolbars expanded and the card does not jump while scrolling.
- **Controls without payload changes**:
  - meal period as a segmented control;
  - walking time as a 1–30 minute slider with a free-entry field;
  - budget as quick picks with a custom amount;
  - dietary needs as multi-select chips.
  - The request body is identical to the old selects.
- **Decision view**: when the shortlist reaches 3, or the user finishes early, the deck is replaced by a
  comparison: horizontal on desktop, stacked on phones.
- **States**:
  - button-level loading that keeps the double-submit guard and idempotency keys;
  - a skeleton shown only if loading takes longer than 250 ms;
  - persistent error toasts;
  - inline location errors;
  - an empty-round illustration;
  - a phone account menu.
- **Accessibility**:
  - focus moves to each view's heading;
  - a screen-reader live region;
  - ← / → shortcuts that are ignored while typing or when a dialog or menu is open;
  - 44 px touch targets;
  - `prefers-reduced-motion`;
  - `env(safe-area-inset-*)` for iPhone notches and the home indicator.

## Validation

- Real-browser screenshots at 1440×900, 1280×720, 390×844 and 375×667 (Chromium). The checks
  confirmed no horizontal overflow and the swipe buttons above the fold at every size.
- WebKit iPhone emulation using Safari's visible viewport for SE (3rd gen), 13 mini, 15 and 15 Pro
  Max: buttons above the fold and touch drag working. Landscape safe areas were simulated with a
  47 px inset.
- Browser test scripts were updated for the new controls and pass. The release was accepted on real
  devices through the preview URL before traffic was switched.

## Results

| Viewport | Like-button bottom / visible height |
|---|---|
| Desktop 1440×900 | 881 / 900 |
| Desktop 1280×720 | 701 / 720 |
| iPhone SE (3rd gen), Safari | 659 / 667 |
| iPhone 13 mini, Safari | 621 / 629 |
| iPhone 15, Safari | 651 / 659 |

<p align="center">
  <img src="assets/screenshots/before-after-desktop.png" width="90%" alt="RC.2 versus RC.3 swipe view on desktop">
</p>

The tokens and components are defined in [`frontend/design-system.css`](../frontend/design-system.css).

## Limitations

- In phone landscape (about 340 px tall), the swipe buttons require scrolling.
- `svh` needs iOS 15.4 or later. Older versions fall back to `100vh`, where the buttons may need
  scrolling.
- iPhone checks were emulated, plus manual acceptance; there are no automated tests on physical devices.
