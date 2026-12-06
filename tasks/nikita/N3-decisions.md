# N3 · Make decisions D1 to D12

**Owner:** Nikita · **Time:** about 30 minutes · **Starts:** Sun 6 Dec · **Done by:** Mon 7 Dec, before the call

## What this is and why

Twelve decisions shape the plan. The lead has settled them; the table says what was decided. D2, D4, D6 and D12 are confirmed with the team at the call.

## Decisions

| Id | Decision | Recommendation | State |
|---|---|---|---|
| D1 | Project golden cases: keep six CINEA cases reworded (4 are not railway) or use 6 cases grounded in the Koralm, grant, ECA and corridor documents | Use the 6 document-grounded cases | **Settled.** The A2 page uses the 6 document-grounded cases. |
| D2 | Conflicting sources (Eurostat vs KSH): fixed ranking, or no ranking in code | No ranking in code: show every publisher's value and definition, state which one is used and why, flag the difference | **Settled** on 6 Dec. Andrey's round-2 labels set the expected behaviour. |
| D3 | Data to load | 10 PDFs keyword-only; no new statistics except the electrification series from PR #164 if green | **Settled** |
| D4 | PR #164 scope before freeze | The old repository is a private archive. Lev reopens the work in the new repository from `codex/parser-handoff`, in three parts, most important first: 1 electrification profile (if it separates cleanly), 2 native readers and news routing, 3 legacy converter. Each part must pass CI and `./scripts/check <lanes>`. | **Settled**; see [L1](../lev/L1-rebase-pr-164.md) |
| D5 | Eight finished lane branches | All eight get merged, each re-tested live. The speed and loading-placeholder ones are kept minimal. | **Settled** |
| D6 | Models for demo, measurement, judge; spend cap | Demo and dev on the hosted low-cost profile under the 10 USD cap. Teammates never get Nikita's key: Lev runs the measurement with the course model (Qwen, university VPN) or Lev's own key. The judge is a different model from the answering model. | **Settled**; Lev confirms the VPN at the call |
| D7 | Shared demo access for Andrey | The stack runs on Nikita's laptop, shared through Tailscale (device share, app exposed with `tailscale serve`), open only in testing windows | **Settled** |
| D8 | Kickoff time | Mon 7 Dec, evening, 45 minutes; confirm the time zone | **Settled** |
| D9 | Andrey's promised-versus-actual use case | Planned after the urgent first days, only if time allows before the freeze: first a web cache, then "claim vs actual" for any stored document (see [implementation.md](implementation.md), items I22 and I23). Koralm documents are the first test case. Until it lands, show the Koralm cost question as the closest live case. | **Settled** (planned, not done) |
| D10 | Data bundle hosting | GitHub release asset (same access as the repo, checksummed) | **Settled** |
| D11 | Freeze time and slides location | Tag Tue 15 Dec, 20:00; slides linked from the README | **Settled** |
| D12 | Repository access | The new repository is public; no read collaborators needed. Lev accepts the collaborator invite and re-clones. | **Settled** |

## Done when

- Each row has a decision, written here or in [T1](../team/T1-kickoff-call.md).
