# Stable document tools for E2

The JSON schemas in `contracts/tools/docs_{search,read}.model.schema.json`,
`contracts/schema/result.schema.json` and `document-read.schema.json` remain the
wire contract. Required argument keys stay present, including nullable filters.
Both tools consume the caller's existing TF `manifest_handle`; they do not
refreeze, select current corpus views, or create a private document snapshot.

| Operation | Wire kind / handle kind | Stored kind | Data |
|---|---|---|---|
| `docs_search` | `docs_search` / `passage_set` | `search_hits` | `{hits, documents_considered, fetch_candidates, keyword_engine}` |
| `docs_read` | `docs_read` / `passage` | `passage_window` | unchanged `DocumentRead` window |

Search accepts a 1–240 character query and **1–8 hits**. Each returned hit exposes
`passage_id`, `document_id`, `evidence_id`, `page`, `title`, `issuer`,
`issued_date`, `language`, `snippet`, `strength`, `heading_path`, `bbox_norm`,
retention/display policy and the keyword engine
defined by `SearchHit`. `issuer` is the server publisher label; `issued_date` and
metadata `publication_date` are the lower bound of the stored publication period,
or null. A lower bound does not establish day precision. Capture/import timestamps
must not substitute for an unknown publication date. Search snippets alone cannot
authorize quotes.
Cursor, project-link filters and unsupported taxonomy refuse explicitly.
Ranking scores remain internal; every exposed hit is addressable without hidden
preview truncation. `fetch_candidates` is currently empty for retained search.

Read accepts a selected `passage_id`, null `document_id`/`page`, an `offset`, and
`max_chars` 128–1500. Its data contains the unchanged text, `start`, `end`,
`next_offset`, evidence/document/passage IDs, effective strength and retention/
display policy. Offsets are half-open **Unicode code points**, not UTF-16 indices
or bytes. An empty EOF is valid but cannot supply a quote. `locator.page` and
normalized PDF boxes locate a page; `locator.selector` preserves the existing
HTML selector when the retained source is HTML. Do not infer a page for HTML.

The MCP response metadata carries `railway/sources` (existing stream source
shape) and `railway/attribution`:

```
{source_id, title, publisher, publication_date, edition_ref, known_from, publisher_url}
```

These fields come from scoped server metadata, not model arguments. E2 should
join metadata to the read's evidence ID, retain its exact window and locator,
and call TF `resolve_quote(..., read_handles=[...])` before attributing any quote.
The closed `DocumentRead` JSON shape is intentionally unchanged. The resolver
checks task ownership, frozen manifest identity, policy and read containment.
It returns the server text and offsets; callers must not replace it with model
text. A correct exact quote still needs a separate relevance assessment.

`railway/facts` exposes passage IDs with document/evidence/page keys (and read
offsets); passage representation IDs are never fabricated as core-record edges.
Publication of a newer family does not alter old reads or saved quotation targets.
Effective numeric strength from evpub/TF is preserved; no document amount is
promoted to a calculation or verdict by these adapters.
