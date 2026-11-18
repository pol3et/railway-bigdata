Build an offline reviewer pack with:

```sh
python -m labelling.reviewer_pack --config tasks.json --out reviewer-tasks.html
```

The config contains `title`, `reviewer` (the issued assignee), optional trusted
`instructions_html`, and `tasks`. Each task has a distinct HTML-safe `id`, `title`,
absolute `path`, expected page `sha256`, and `kind` (`judgement` or `transcription`).
The builder verifies embedded bundle hashes and assignment, checks every judgement
for its signed case card and English reading text, then embeds the pages and their
hashes. It writes a sibling `.manifest.json` with the pack hash and source hashes.

Judgement payloads carry optional `review_context` for compatibility with archived
issuances. A pack refuses archived judgements without context. Prepare the context
before calling Review: `case_card` formats structured claim fields;
`translate_passages` makes one forced gateway call and binds each display translation
to its original UTF-8 text hash, model and prompt version. Supply an authenticated,
durable ModelRunRef. Publisher English must refer to captured evidence. No translation
runs in the browser and the return contains only the issued identity and labels.

Reviewer bundles hide annotation and corrected-payload controls. Other roles retain
them. Task problems are optional return-row metadata, stored by Review in
`review.verdict.sub_labels.return_row.problem`; older returns remain importable.
Transcription keeps the existing bundle identity and browser storage key.
