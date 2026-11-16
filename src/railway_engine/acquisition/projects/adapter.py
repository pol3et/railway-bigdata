"""Source adapter consumes R's gateway; it never enqueues work."""

from datetime import UTC, datetime
from uuid import UUID

import yaml

from .contracts import ROOT
from .portfolio import PARSER_VERSION, digest, parse_csv
from .seeds import item_ref


class PortfolioAdapter:
    def __init__(self, source_id):
        self.source_id = source_id

    def discover(self, ctx, spec, watermark):
        spec = spec or yaml.safe_load(
            (ROOT / "config/sources/projects.yaml").read_text()
        )
        yield from (item_ref(item) for item in spec["items"])

    def fetch(self, ctx, ref, prior):
        return ctx.http.fetch(ref, source_id=self.source_id)

    def parse(self, ctx, artifact):
        # Wire clocks and evidence IDs are assigned by the publication host.
        with ctx.store.open(
            artifact["sha256"],
            {"purpose": "parse", "actor_context": actor_context(ctx)},
        ) as f:
            data = f.read()
        for row in parse_csv(data, ctx.file_kind, artifact["sha256"], self.source_id):
            yield row.wire(ctx.record_context(row))


def register(source_id):
    from railway_engine.acquisition.gateway.handlers import register_source

    spec = yaml.safe_load((ROOT / "config/sources/projects.yaml").read_text())

    def continuations(handoff):
        kind = next(
            (
                item["id"]
                for item in spec["items"]
                if item["url"] == handoff["source_url"]
            ),
            None,
        )
        if kind is None:
            raise ValueError("Unknown portfolio capture URL")
        fetch_id = str(UUID(handoff["fetch_id"]))
        captured = datetime.fromisoformat(handoff["captured_at"])
        if captured.tzinfo is None:
            raise ValueError("Capture time must include a timezone")
        yield {
            "processor_key": "acq.projects_parse@1",
            "payload": {
                "artifact_sha": handoff["artifact_sha256"],
                "parser_id": "cinea_csv:" + kind,
                "parser_version": PARSER_VERSION,
                "config_digest": digest(
                    {"parser": "cinea_csv@" + PARSER_VERSION, "kind": kind}
                ),
                "source_id": str(source_id),
                "captured_at": captured.astimezone(UTC)
                .isoformat()
                .replace("+00:00", "Z"),
                "fetch_id": fetch_id,
            },
        }

    register_source(
        source_id, PortfolioAdapter(source_id), spec, continuations=continuations
    )


class NoticeAdapter:
    def __init__(self, source_id):
        self.source_id = source_id
        self.coverage = None

    def discover(self, ctx, spec, watermark):
        import json

        from .notices import search_page, reconcile_coverage

        spec = (
            spec
            or yaml.safe_load((ROOT / "config/sources/projects.yaml").read_text())[
                "procurement"
            ]
        )
        count = 0
        self.coverage = {
            "status": "pending",
            "periods": {},
            "publications": {},
            "search_artifact_shas": [],
        }
        for page in range(1, spec["max_pages"] + 1):
            ref = {
                "item_key": f"koralm-eforms-search:{page}",
                "url": spec["endpoint"],
                "method": "POST",
                "params": {
                    "query": spec["query"],
                    "fields": ["publication-number", "notice-subtype"],
                    "page": str(page),
                    "limit": str(spec["page_size"]),
                },
                "upstream_version": None,
                "expected_media": "application/json",
                "size_hint": None,
                "member_of": None,
            }
            try:
                fetched = ctx.http.fetch(ref, source_id=self.source_id)
                if not fetched.get("artifact_sha"):
                    raise ValueError("TED search unavailable")
                self.coverage["search_artifact_shas"].append(fetched["artifact_sha"])
                with ctx.store.open(
                    fetched["artifact_sha"],
                    {
                        "purpose": "notice_discovery",
                        "actor_context": actor_context(ctx),
                    },
                ) as f:
                    response = json.load(f)
                refs, more = search_page(
                    response, page=page, limit=spec["page_size"], coverage=self.coverage
                )
            except Exception:
                self.coverage["status"] = "failed"
                self.coverage["source_failed"] = True
                raise
            count += len(refs)
            yield from refs
            if not more:
                self.coverage.update(
                    {
                        "discovery_complete": True,
                        "matched_count": count,
                        "search_artifact_sha": fetched["artifact_sha"],
                    }
                )
                reconcile_coverage(self.coverage)
                return
        self.coverage.update(
            {
                "status": "capped",
                "matched_count": count,
                "limit": spec["max_pages"] * spec["page_size"],
            }
        )


def actor_context(ctx):
    if hasattr(ctx, "actor_context"):
        return ctx.actor_context
    return {
        "workspace_id": str(ctx.handler.request.workspace_id),
        "user_id": str(ctx.handler.request.user_id)
        if ctx.handler.request.user_id
        else None,
    }
