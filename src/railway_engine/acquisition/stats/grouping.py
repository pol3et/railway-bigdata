"""Same-window statistics receipts; content manifests exclude capture identity."""

import hashlib
from pathlib import Path
from uuid import UUID

from railway_engine.jobs.worker import JobError
from . import parser

MAX_INPUT_BYTES = 32 * 1024 * 1024
POLICY = "statistics-group/1"


class StatisticsGrouping:
    def __init__(self, spec, source_id):
        from .adapter import StatisticsAdapter

        self.spec, self.source_id = spec, str(UUID(str(source_id)))
        datasets = spec.get("datasets", [])
        allowed = (
            {"sza0016"}
            if spec.get("source_key") == "ksh-statistics"
            else {"rail_pa_total", "rail_pa_quartal", "rail_go_total"}
        )
        if (
            spec.get("source_key") not in {"ksh-statistics", "eurostat-statistics"}
            or not datasets
            or len(set(datasets)) != len(datasets)
            or not set(datasets) <= allowed
        ):
            raise JobError("GROUP_SPEC_INVALID")
        self.datasets = sorted(datasets)
        try:
            self.expected = {
                i["item_key"]: i
                for i in StatisticsAdapter(source_id).discover(None, spec, None)
            }
        except (KeyError, TypeError, ValueError) as exc:
            raise JobError("GROUP_SPEC_INVALID") from exc
        self.spec_digest = parser.digest({"requests": self.expected, "policy": POLICY})

    def validate_inputs(self, dataset, inputs):
        try:
            if dataset not in self.datasets or set(inputs) != set(self.slots(dataset)):
                raise parser.SchemaDrift("Missing group inputs")
            if any(not data for data in inputs.values()):
                raise parser.SchemaDrift("Empty group input")
            if any(len(data) > MAX_INPUT_BYTES for data in inputs.values()):
                raise JobError("GROUP_INPUT_TOO_LARGE")
            data = inputs["data"]
            if data.lstrip().startswith(b"<"):
                raise JobError("GROUP_DATA_NOT_READY")
            batch = parser.parse_bytes(data, dataset)
            if dataset == "sza0016":
                return batch
            toc = parser.read_toc(inputs["toc"])
            if (
                dataset not in toc
                or not parser.reconcile(batch, toc[dataset]["values"])["matches"]
            ):
                raise parser.SchemaDrift("TOC count mismatch")
            parser.structure_codes(inputs["structure"], dataset)
            root = parser.xml_root(inputs["structure"])
            local = lambda node: node.tag.split("}")[-1]
            ds = next(
                n
                for n in root.iter()
                if local(n) == "DataStructure" and n.get("id", "").lower() == dataset
            )
            for dimension in (n for n in ds.iter() if local(n) == "Dimension"):
                refs = [
                    r
                    for e in dimension.iter()
                    if local(e) == "Enumeration"
                    for r in e
                    if local(r) == "Ref"
                ]
                if len(refs) != 1:
                    raise parser.SchemaDrift("Unresolved dimension enumeration")
                ref = refs[0]
                lists = [
                    n
                    for n in root.iter()
                    if local(n) == "Codelist"
                    and n.get("id") == ref.get("id")
                    and all(
                        not ref.get(k) or n.get(k) == ref.get(k)
                        for k in ("agencyID", "version")
                    )
                ]
                if len(lists) != 1:
                    raise parser.SchemaDrift(
                        "Missing or ambiguous referenced code list"
                    )
                codes = {n.get("id") for n in lists[0] if local(n) == "Code"}
                if not codes or any(
                    c.dimensions[dimension.get("id")] not in codes for c in batch.cells
                ):
                    raise parser.SchemaDrift("Data code not in retained code list")
            return batch
        except (parser.SchemaDrift, KeyError, StopIteration) as exc:
            raise JobError("SOURCE_SCHEMA_CHANGED") from exc

    @staticmethod
    def slots(dataset):
        return ("data",) if dataset == "sza0016" else ("data", "toc", "structure")

    def manifest(self, dataset, hashes):
        from railway_engine.storage.manifests import validate_manifest

        if dataset not in self.datasets or set(hashes) != set(self.slots(dataset)):
            raise JobError("GROUP_SPEC_INVALID")
        roles = [(hashes["data"], "data")]
        if dataset != "sza0016":
            roles += [
                (hashes["toc"], "structure"),
                (hashes["structure"], "structure"),
                (hashes["structure"], "codes"),
            ]
        body = dict(
            version=1,
            inputs=[
                dict(sha256=sha, role=role, version="sha256:" + sha, member_path=None)
                for sha, role in sorted(set(roles))
            ],
            parent_manifests=[],
            recipe={
                "processor_key": "acq.stats_parse@1",
                "processor_version": parser.VERSION,
                "code_sha256": hashlib.sha256(
                    Path(parser.__file__).read_bytes()
                ).hexdigest(),
                "models": [],
                "pages": [],
                "settings": {
                    "dataset": dataset,
                    "source_id": self.source_id,
                    "base_config_digest": parser.configuration_digest(dataset),
                    "grouping_policy": POLICY,
                    "spec_digest": self.spec_digest,
                },
            },
        )
        validate_manifest("input_manifest", body)
        return body

    @staticmethod
    def _sql(connection, query, args):
        from psycopg import Error
        from psycopg.rows import dict_row

        try:
            with connection.cursor(row_factory=dict_row) as cur:
                return cur.execute(query, args).fetchall()
        except Error as exc:
            code = exc.diag.message_primary or ""
            if code.startswith("GROUP_") and code.replace("_", "").isalnum():
                raise JobError(code) from exc
            raise

    def prepare(self, connection, *, claim, payload, items):
        if payload != {
            "source_id": self.source_id,
            "window": claim.run["payload"]["window"],
        }:
            raise JobError("GROUP_SPEC_INVALID")
        expected = [
            {
                "processor_key": "acq.fetch@1",
                "payload": {
                    "source_id": self.source_id,
                    "item": ref,
                    "window": payload["window"],
                    "artifact_class": self.spec.get(
                        "artifact_class", "publisher_response"
                    ),
                },
            }
            for ref in self.expected.values()
        ]
        if sorted(items, key=parser.digest) != sorted(expected, key=parser.digest):
            raise JobError("GROUP_SPEC_INVALID")
        for dataset in self.datasets:
            self._sql(
                connection,
                "SELECT acq.open_stats_group(%s,%s,%s,%s)",
                (claim.run["id"], claim.worker, dataset, self.spec_digest),
            )

    def accept(self, connection, storage, *, claim, payload, handoff):
        from railway_engine.storage.store import (
            MountUnavailable,
            IntegrityError,
            ArtifactUnavailable,
        )

        try:
            return self._accept(
                connection, storage, claim=claim, payload=payload, handoff=handoff
            )
        except (MountUnavailable, IntegrityError, ArtifactUnavailable, OSError) as exc:
            raise JobError("GROUP_INPUT_UNAVAILABLE") from exc

    def _accept(self, connection, storage, *, claim, payload, handoff):
        from railway_engine.storage.manifests import ManifestStore

        if storage.db is not connection:
            raise JobError("GROUP_CONNECTION_MISMATCH")
        key = payload["item"]["item_key"]
        if (
            payload["source_id"] != self.source_id
            or payload["item"] != self.expected.get(key)
            or payload != claim.run["payload"]
        ):
            raise JobError("GROUP_IDENTITY_MISMATCH")
        if handoff is None:
            raise JobError("GROUP_INPUT_MISSING")
        rows = self._sql(
            connection,
            """SELECT * FROM acq.stats_input_group
            WHERE workspace_id=%s AND source_id=%s AND "window"=%s ORDER BY dataset""",
            (claim.run["workspace_id"], self.source_id, payload["window"]),
        )
        affected = [
            r
            for r in rows
            if key
            in (r["dataset"] + ":data", r["dataset"] + ":structure", "eurostat:toc")
        ]
        if not affected:
            raise JobError("GROUP_NOT_PREPARED")
        completed = []
        for prior in affected:
            if prior["spec_digest"] != self.spec_digest:
                raise JobError("GROUP_SPEC_CHANGED")
            group = self._sql(
                connection,
                "SELECT * FROM acq.add_stats_group_capture(%s,%s,%s,%s)",
                (prior["id"], claim.run["id"], claim.worker, handoff["fetch_id"]),
            )[0]
            if group["sealed_at"] or any(
                group[role + "_fetch_id"] is None
                for role in self.slots(group["dataset"])
            ):
                continue
            inputs, hashes, captures = {}, {}, {}
            for role in self.slots(group["dataset"]):
                capture = self._sql(
                    connection,
                    """SELECT f.*,a.byte_count,a.media_type,
                    r.retention,r.display,r.rights_case,j.payload AS fetch_payload
                    FROM raw.fetch f JOIN raw.artifact a ON a.sha256=f.artifact_sha
                    JOIN ops.run j ON j.id=f.run_id LEFT JOIN acq.rights_check r ON r.id=f.rights_check_id
                    WHERE f.id=%s""",
                    (group[role + "_fetch_id"],),
                )[0]
                if capture["byte_count"] > MAX_INPUT_BYTES:
                    raise JobError("GROUP_INPUT_TOO_LARGE")
                with storage.open(
                    capture["artifact_sha"],
                    {
                        "purpose": "statistics_group",
                        "actor_context": {
                            "workspace_id": str(group["workspace_id"]),
                            "user_id": None,
                        },
                    },
                ) as stream:
                    inputs[role] = stream.read(MAX_INPUT_BYTES + 1)
                hashes[role], captures[role] = capture["artifact_sha"], capture
            self.validate_inputs(group["dataset"], inputs)
            store = ManifestStore(connection, storage)
            sha = store.put(
                "input_manifest",
                self.manifest(group["dataset"], hashes),
                source_id=self.source_id,
                run_id=str(claim.run["id"]),
            )
            store.verify(sha)
            self._sql(
                connection,
                "SELECT acq.seal_stats_group(%s,%s,%s,%s)",
                (group["id"], claim.run["id"], claim.worker, sha),
            )
            data = captures["data"]
            completed.append(
                dict(
                    handoff,
                    fetch_id=str(data["id"]),
                    artifact_sha256=data["artifact_sha"],
                    source_url=data["fetch_payload"]["item"]["url"],
                    captured_at=data["captured_at"].isoformat(),
                    media_type=data["media_type"],
                    retention=data["retention"] or "original_bytes",
                    display=data["display"] or "excerpt",
                    rights_case=data["rights_case"] or "R3",
                    input_manifest_sha=sha,
                )
            )
        return completed
