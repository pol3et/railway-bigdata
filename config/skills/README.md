# Runtime skills

The registry validates repository-owned skill manifests, handler identities,
operation policies, budgets, cards, instructions and transitive tool contracts.
Published versions have immutable SHA-256 pins in `versions.json`.

Every ordinary text turn starts with one forced `route_decision` over active
registry cards. The host removes skills only for unmet structural requirements:
selected-widget shape, scoped held evidence, qualified model tools and authorized
network access. Selection alone never forces an edit. Source text and arbitrary
conversation history do not enter the router prompt.

The route records a primary skill, an optional distinct second choice, and at
most eight catalogue lookups. A first planning call may return `wrong_skill`
only when its schema names that recorded second choice. There is one switch,
with the same deadline, accumulated cost, model/tool counters and observation.
The global 20-model/16-tool bounds remain; entering statistics or refusal narrows
the whole turn to six model calls and eight tool calls, including routing.

Saved Ask actions, pending typed choices and document tokens remain explicit
continuations. Saved Ask actions open data-only ports and do not require a model.
All other text, including help and undo, requires a qualified route call.

Refusal proposes alternatives checked under the destination statistics policy.
It cannot execute a numeric pipeline. When proposed alternatives have no held
cells, the host shows truthful held coverage and checked native examples.

The old lexical routing predicates are deleted. Explanation subject binding and
capability example matching remain inside their skills until A4/C4. Existing
widget edit and project scope binders remain bounded executor checks pending
their owning redesigns; they never select the skill.

`conv.record_skill_selection` stores an append-only model choice matched against
the recorded control calls. A switch preserves the primary attribution and
terminal tool ranges. Gateway calls retain phase roles, receipts and pinned
prompt versions. One host observation covers routing and the final executor.

Run `PYTHONPATH=src python scripts/pin-skills.py` after assigning a new version.
The command refuses to overwrite a published digest. Changed tool dependencies
also require new affected bundle versions. Restart after configuration changes;
the process uses one validated registry snapshot.

Scripted tests prove mechanics and checked outputs. They do not establish live
routing quality, course-model qualification, or confirmed evaluation labels.

When a local approval branch and main used the same version for different content,
main's published pin keeps the plain version key. The historical local pin is
retained with the suffix `+approval.bd65358e`; active merged skills use a new
version and never select these historical keys.
