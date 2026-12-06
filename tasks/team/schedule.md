# Schedule, 6 to 16 December 2026

Times are evening-friendly; Nikita confirms the time zone at the kickoff call (Mon 7 Dec, evening, 45 minutes). "Unlock" means the input a task waits for. The defense is Wed 16 Dec, 20:25 to 20:50. The repository freeze is the tag on Tue 15 Dec at 20:00.

| Day | Nikita (with agents) | Andrey | Lev | Team |
|---|---|---|---|---|
| **Sun 6** | Run the build briefs; start image pulls and builds overnight (I1); merge `tasks/` to main | none | none | none |
| **Mon 7** | [N1](../nikita/N1-publish-and-send.md) send plan page and files; [N3](../nikita/N3-decisions.md) decisions; stack up; restore the review database; data bundle; quickstart draft | [A1](../andrey/A1-table-labelling.md) table labelling (35 min); [A3](../andrey/A3-koralm-passage.md) Koralm passage (10 min) | [L1](../lev/L1-rebase-pr-164.md) reopen PR #164 in the new repo, part 1 first (3-4 h over Mon to Wed) | [T1 kickoff call](T1-kickoff-call.md), 45 min, evening |
| **Tue 8** | Quickstart merged by 12:00; load documents; import A1 and A3; prepare the shared demo (Tailscale); review L1 parts | [A2](../andrey/A2-golden-round-2.md) golden round 2 (60 min) | [L2](../lev/L2-clean-install.md) clean install (afternoon, 1.5 h); L1 part 1 PR, then parts 2 and 3 | [T2](T2-daily-checkin.md) check-in 21:00 |
| **Wed 9** | Shared demo open 10:00 to 22:00; convert and import A2; evaluation command; merge L1 parts if green | [A4](../andrey/A4-testing-round.md) testing round, first half (1 h) | [L3](../lev/L3-testing-round.md) testing round, first half (1 h) | T2 |
| **Thu 10** | Evaluation command ready by 12:00; [N6](../nikita/N6-triage-findings.md) triage findings at 18:00 and start fixes; threat model draft; approval step | A4 second half (1 h); findings file by 18:00 | L3 second half (1 h); [L4](../lev/L4-measurement-run.md) dry run on 10 cases (evening, 1 h) | T2 |
| **Fri 11** | Fix lanes; judge bundle from run 1 by 20:00; valid-output metric | [A5](../andrey/A5-judge-check.md) judge check (45 min, evening) | L4 run 1: all three arms, full set (1.5 h); [L5](../lev/L5-safety-and-llmops.md) starts | T2 |
| **Sat 12** | Merge fixes; judge agreement numbers; report draft; README | [A6](../andrey/A6-recheck.md) re-check (30 min) | L5 safety and LLMOps review (1.5 h) | T2 |
| **Sun 13** | Freeze the evaluation config; report numbers; slides draft by agents | [A7](../andrey/A7-defense-prep.md) study the defense kit (1 h) | L4 final run (1 h) with the frozen config; traces committed | T2 |
| **Mon 14** | [N8](../nikita/N8-backup-recording.md) backup recording (morning); [N7](../nikita/N7-slides.md) slides final by noon; README contributions merged | A7 own talk parts; [T3](T3-readme-contributions.md) README paragraph (15 min) | [L6](../lev/L6-readme-and-defense.md) README paragraph and talk part (1 h) | [T4 rehearsal 1](T4-rehearsal-1.md), 60 min, evening |
| **Tue 15** | Fix rehearsal issues by 16:00; [N9](../nikita/N9-freeze-and-submit.md) freeze tag 20:00; submit links | [T5](T5-rehearsal-2-and-freeze.md) | T5 | T5 rehearsal 2, 18:00, 45 min; freeze |
| **Wed 16** | Tech check 19:45; defense 20:25 | [T6](T6-defense-day.md) | T6 | T6 defense |

Time per person: Andrey about 8.5 hours over 9 days; Lev about 15 hours; both include calls and rehearsals.

Critical path: stack, then quickstart, then Lev's install; review database restore and imports, then the golden set (about 60 cases); shared demo, then the testing round, then fixes, then the final run, then the report, then slides and recording.
