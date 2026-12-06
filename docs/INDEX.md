# Documentation Index

This documentation set is the project-local starting point for agents and contributors.

| Document | Purpose |
|---|---|
| `../AGENTS.md` | First-read agent router and hard rules. |
| `../README.md` | Project overview and current status. |
| `../TASK.md` | Course task requirements and acceptance criteria. |
| `CODEMAP.md` | Current file tree and module responsibilities. |
| `ARCHITECTURE.md` | Target architecture and data flow. |
| `DATA_CONTRACTS.md` | Data contracts between Bronze, Silver, and Gold. |
| `PIPELINE.md` | Intended Bronze -> Silver -> Gold run sequence and current wiring gap. |
| `SILVER_DESIGN.md` | Hybrid Silver design: deterministic numeric merge and bounded LLM extraction. |
| `LLM_EXTRACTION_DESIGN.md` | GAP-050 news LLM prompt, cache, retry, lifecycle, and run-manifest design. |
| `GOLDEN_SET_PROTOCOL.md` | GAP-043 synthetic seed fixture caveat and future Sonnet-labeling protocol for a real news golden corpus. |
| `WORKSTREAMS.md` | Parallel ownership boundaries for contributors. |
| `WORK_SPLIT.md` | Classmate ownership model, sync points, and done criteria. |
| `PARSER_WORK_LOG.md` | Rolling parser inventory, bounded live evidence, source-to-feature matrix, and owner-ready parser waves. |
| `AGENTIC_WORKFLOW.md` | How agents should work, log, and hand off. |
| `VERIFICATION.md` | Verification strategy and evidence requirements. |
| `OPERATIONS.md` | Scheduler deployment, degradation behavior, run-evidence manifests, and native timer runbook. |
| `GAP_REGISTER.md` | Owner-ready gap register and test failure mapping. |
| `GAP_TASKS.md` | Per-gap implementation specs — one pick-up-cold task each (context, steps, Definition-of-Done contract, verification), grouped by urgency. |
| `STATE_AND_ROADMAP.md` | Authoritative state snapshot, data inventory, task 9-12 status, completion roadmap, and big-data engine decision. |
| `TASKS.md` | Canonical named task board (stable slug names cross-linked to chat, roadmap phases, and gap IDs). |
| `index.html` | Team defense plan (goals, grading map, route to 16 Dec, each person's list). Served via GitHub Pages at https://pol3et.github.io/railway-bigdata/ . |
| `pipeline.html` | Former visual status dashboard (pipeline line, inventory, stages, engine). |
| `ORGANIZATION_PLAN.md` | Staged plan to turn the dump into a clean repo. |
| `MERGE_STRATEGY.md` | Clean GitHub repo merge plan and gap register. |
| `TEST_FIRST_INTEGRATION_PLAN.md` | Next-session plan to add tests before merging code. |
| `NEXT_SESSION_HANDOFF.md` | Resume-oriented handoff for the next agent/session. |
| `PROGRESS_LOG.md` | Single persistent session log and findings ledger. |

Keep this index updated whenever a new durable doc is added.
