# Runtime skills — E1 compatibility foundation

`skill.yaml` is JSON-compatible YAML validated against
`contracts/schema/skill.schema.json`. The registry loads repository files only,
resolves handlers through the closed Python table, validates tools and budgets,
and pins each manifest, prompt and transitive tool-schema dependency with SHA-256.

This implements steps 1–4 of the skills design. The ordered rules preserve the
existing dispatch: pending edit answer (except a document choice), undo,
capabilities, selected sources, E0 explanation refusal, edit, document, project,
statistics fallback. Statistics receives its lookup/compare id after the existing
scope binder resolves the recipe. Both statistics bundles still contain the same
instructions and six tools. Edit still offers `route_decision`. No classifier,
shadow selection, trigger harness, chaining or web tools run.

The draft `explain-change` card describes E2's intended interface. Its proposed
handlers are explicitly unavailable, activation is rejected, and `SkillRun`
rejects every non-active bundle. Live explanation requests retain the E0 refusal.
The card's evaluation paths are reserved for that later work, not claimed tests.
Existing active skills inherit the baseline behavior; their gate thresholds are
targets, not evidence of a new course-model qualification.

Active prompts moved byte-for-byte from `config/prompts/`. Archived `router.md`
and `final.md` remain there because archived-prompt checks and `router_messages`
still read them. They cannot be loaded as live instructions.

Run `PYTHONPATH=src python scripts/pin-skills.py` to pin a new version. It refuses
to overwrite an existing version's digest. Changed contract dependencies also
require new affected skill versions. Restart the service after changing config;
the process uses one validated registry snapshot.

Admission stores the selection in `conv.agent_run.route_plans`, the registry
digest in `prompt_manifest_version`, and the existing profile fields. Migration
`0047a_skill_selection.sql` adds the scoped write function and permits only those
metadata fields to change during a running run. It adds no tables or columns.
The shared terminal writer fills actual tool sequence ranges and outcome.
Gateway calls carry `skill:<id>@<version>` in `ops.model_call.prompt_version`.

An owner/admin query for attribution (aggregate calls before joining to avoid
multiplying turns):

```sql
WITH calls AS (
  SELECT agent_run_id, prompt_version, count(*) AS model_calls
  FROM ops.model_call GROUP BY agent_run_id, prompt_version
)
SELECT a.id, a.status, p->>'skill_id' AS skill_id,
       p->>'skill_version' AS skill_version, p->>'decision' AS decision,
       coalesce(c.model_calls, 0) AS model_calls
FROM conv.agent_run a CROSS JOIN LATERAL jsonb_array_elements(a.route_plans) p
LEFT JOIN calls c ON c.agent_run_id=a.id
  AND c.prompt_version='skill:'||(p->>'skill_id')||'@'||(p->>'skill_version');
```

Compatibility evidence lives in `tests/engine/RL/test_skills.py`, with fixtures
captured from integration `875b7d4` before changing the loops. Twenty boundary
replays compare complete event payloads and port call order; only elapsed timing
fields are normalized. Model-visible messages/tool definitions are hashed too.
Registry tests compare all active tool lists, descriptions, limits and prompt
bytes to the pre-migration snapshot. Existing RL/LU/BE/DT regressions exercise
completed numeric, edit/undo, pending and document journeys with scripted models.
