# SRE Command Center redesign

This update is a visual-layer redesign of the existing React application.

## What changed
- Added `src/design/redesign.css` with the graphite/lime SRE Command Center visual system.
- Added distinct light and dark semantic token palettes; the existing theme toggle and persisted theme preference continue to work.
- Refined navigation rail, active states, spacing, typography, panels, controls, tables, forms, banners, login surface, and mobile navigation.
- Loaded the redesign stylesheet after the existing component styles so it can restyle the existing pages without changing their component contracts.

## What was intentionally preserved
- Existing page components and routing.
- API client and endpoint contracts.
- Authentication and role-based navigation.
- SRE-agent chat, incidents, approvals, memory, documents, connectors, costs, and settings behavior.
- Existing responsive navigation behavior.

## Build
`npm ci && npm run build`

The production build was verified successfully in the supplied environment.
