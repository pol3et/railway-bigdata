# Theme switch research — 2026-11-17

Local evidence: web/app/layout.tsx owns the Next.js HTML document; no web/index.html exists. tokens.css has media-only dark overrides. Workspace.tsx has the report top bar. widgets/views.tsx resolves colours once per chart render, so a CSS-only theme toggle leaves SVGs stale. Inspector/code/disclosures use tokens; PassageView's PDF overlay uses a literal black scrim.

Research MCP status: Ref search unavailable: "Not enough credits. Visit https://ref.tools/account to upgrade." Context7 resolve/query succeeded for /mdn/content.

Primary reference: https://github.com/mdn/content/blob/main/files/en-us/web/css/reference/values/color_value/light-dark/index.md — light-dark selects one of two colours from the used color-scheme, and supports custom properties. Use paired colour tokens once, with explicit and media selectors selecting the scheme. SVG rendering needs resolved CSS colours at the adapter boundary.

Plan: <home>/work/railway-bigdata/.ship/orchestration/railway-design/lanes/b-theme-switch/a1/PLAN.md. Add a storage-safe external theme store, pre-paint root-head bootstrap and keyboard radio group; re-render charts on resolved-theme changes. Keep existing geometry and PDF pixels. Verify with synthetic fixtures only, never claim live railway evidence.

Executed verification: U 64 passed (including 8 theme/store/bootstrap tests), TypeScript typecheck passed; VW 59 passed (including 2 new Chromium checks); contracts 64 passed. Browser checks verify pre-React paint, persistence/reload, keyboard/focus/tooltip, OS changes on mounted charts, SVG axes/grid/series/native tooltip, narrow header, inspector/code/disclosure and PDF modal chrome. Axis text contrast: light 7.732:1, dark 8.373:1. Minimum of all eight series: light 3.117:1, dark 5.487:1. Three formerly pale light series were darkened; dark palette retained.

Evidence: absolute attempt directory above contains check logs, theme-contrast.json and light/dark/system board, inspector and PDF chrome PNGs. Inspector screenshots use the existing conversation resize control so conversation remains partially visible beside the unchanged overlay. The PDF fixture intentionally holds its image loader pending to inspect chrome; no real document rendering or live integration is claimed. No hosted model, GitHub, service/port or container calls were needed.
