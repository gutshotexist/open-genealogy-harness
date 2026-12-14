# Родословная: interface design system

The product is sober professional research software. It uses a light, flat,
document-oriented interface. Organization pages never preselect or feature one
family. Each family exists as an independent `ResearchCase` and gets a separate
case workspace after explicit selection.

## Fonts

- Display and family names: `Literata`, Georgia, serif.
- Application chrome and body: `IBM Plex Sans`, system-ui, sans-serif.

## Colors

- Canvas: `#f7fafb`
- Surface: `#ffffff`
- Subtle surface: `#f0f5f6`
- Selected row: `#e8f2f4`
- Primary text: `#17242a`
- Muted text: `#617078`
- Quiet text: `#53666e`
- Divider: `#d7e0e4`
- Strong divider: `#bac9cf`
- Accent: `#006b73`
- Accent hover: `#005860`
- Danger: `#b33b32`
- Success: `#367556`
- Warning: `#92621e`

## Typography ramp

- 12px: table labels, metadata and compact controls. Never smaller.
- 14px: body, navigation, buttons and table values.
- 16px: supporting page copy and section titles.
- 20px: case names and secondary headings.
- 28px: major in-page title.
- 36px: portfolio and case page title.

Body line height is 1.45–1.65. Visible functional text never goes below 12px.

## Shape and elevation

- Radii: 6px, 10px and 14px only.
- Full pills are reserved for compact status tags and progress tracks.
- Use 1px dividers and flat surfaces. Do not pair hairline borders with wide
  shadows. Dialogs may use an opaque scrim but no decorative glass blur.

## Layout

- 232px sidebar, 84px top bar, open main field.
- Portfolio uses one semantic list/table and a right work rail divided by a
  vertical rule. No bento grid, metric cards or family hero.
- Case details open only after selecting a case and may show that case's family
  graph and documents.
- Review is a three-pane task surface. Its pane borders express application
  structure, not decorative cards.

## Prohibited AI-slop patterns

No gradients, radial spotlights, dark neon, glassmorphism, glow, decorative
pulses, uppercase eyebrow labels, giant metric cards, icon tiles over headings,
nested cards, huge radii, ornamental pills, marketing copy or animated imagery.
