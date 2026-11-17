# B1 country budget and statistics views

Date: 2026-11-17. Local research and synthetic validation only.

Read the binding agentic-design sections 7.6–7.7, 8, B1 build row and decision 13, plus the common lane contract. Reviewed salvage commit `f7b7b3d` against current catalogue, workspace, preset and frontend implementations. Existing frontend supports bar/table; missing pieces were the statistics preset guard, 30-country budget, cross-section category placement and read-side ordering. The salvage line rule (two periods for multiple series) applies directly. No question interpretation changes were adopted.

Presentation sorting lives in the shared preset compiler so Ask-file results and saved widgets use identical behavior. Native cross-sections sort by exact Decimal values with absent/partial cells last. A registry `rank` column preserves the operation's supplied order. The source remains unchanged; render row identities and source buttons stay bound to the original cells. Country bars use the series field as their category and omit a redundant grouped offset.

Public integration API remains `compile_view(preset, execution, source, widget_id=..., version=..., citations=..., cell_metadata=...)`. Ranking operations must retain the original measure as `Source.value_field`; rank is a separate column. The parent implements Pipeline-based checks and Ask-file execution.

Evidence: 119 targeted Python tests passed, including TypeScript checking; 33 widget Node tests passed. Red runs reproduced cap, ordering, category, decimal precision, preset guard and two-period line gaps. Seven database-summary cases were accidentally included once and failed at connection setup on port 55452; no integration result is claimed. Existing frontend JSDOM canvas/Vega opacity warnings remain.

Ref documentation search was attempted but returned "Not enough credits. Visit https://ref.tools/account to upgrade." Implementation rests on local code and tests; no external API claim depends on that search.
