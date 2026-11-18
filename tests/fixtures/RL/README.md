# Live statistics admission fixture

`live-statistics-context.json` contains public catalogue metadata and routing
lookup results captured from the failed demo turn at integration `4dcc5a5`, with
statistics skill 1.11. It contains no observation cells, provider responses,
headers, credentials, or environment settings. The provenance field records the
run identity and date; it is evidence, never an input to language interpretation.

`tests/engine/RL/test_request_admission.py` feeds this context to the current real
statistics assembler, selected skill, model ports, and gateway. Only database I/O
and provider transport are replaced. Before the fix it reproduced
`ModelUnavailable: Request exceeds conservative input capacity`; the transport
was never reached. It now reaches the recording transport with the hosted
profile's default capacity and role settings. An oversized request still fails
before I/O. Tests also cover every active model-backed skill bundle, repair roles,
and a maximum-length Unicode question with repair headroom.
