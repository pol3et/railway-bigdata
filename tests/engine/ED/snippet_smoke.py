"""Offline container smoke of sampled comparison; all inputs are synthetic."""

import hashlib
import json
from pathlib import Path
import sys
from time import monotonic

from railway_engine.evaluation.documents.cli import write_report
from railway_engine.evaluation.documents.runner import compare
from railway_engine.evaluation.documents.snippets import SAMPLER


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    source = out / "synthetic.txt"
    source.write_bytes(b"SYNTHETIC")
    region = dict(id="sample", text="synthetic railway", kind="text", bbox_norm=[0, 0, 1, 1])
    gold = dict(page_id="synthetic", page_no=1, language="de", page_kind="prose",
                artifact_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                human_confirmed=True, confirmed_by="synthetic-test-only", confirmed_at="synthetic",
                cells=[], regions=[region], reading_order=[])

    class Reader:
        revision = "synthetic"
        def __init__(self, regions):
            self.regions = regions
        def read(self, data, selected, *, deadline):
            return dict(cells=[], regions=self.regions, status="accepted", retention="original_bytes")

    report = compare(dict(pages=[dict(gold=gold, source_path=str(source))]),
                     dict(text_layer=Reader([]), structural=Reader([region])),
                     sampler=SAMPLER, deadline=monotonic()+10, cancel=lambda: False)
    assert report["recommendation"] == "structural"
    assert not report["answer_path_qualified"]
    assert report["rows"][1]["metrics"]["snippets_found"]["numerator"] == 1
    assert report["complete_tables"] == "not measured"
    write_report(out, {}, report, synthetic=True)
    print(json.dumps(dict(synthetic=True, recommendation=report["recommendation"],
                          complete_tables=report["complete_tables"],
                          answer_path_qualified=report["answer_path_qualified"])))
    source.unlink()


if __name__ == "__main__":
    main(sys.argv[1])
