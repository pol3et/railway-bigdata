"""Resolve saved project claim bindings without client-side quotation slicing."""

from railway_engine.runtime.routing.project_checks import money_template


def resolve_project_display(answer, resolve):
    claims = []
    for claim in answer["claims"]:
        if claim["quote_refs"]:
            if len(claim["quote_refs"]) != 1 or claim["value_refs"]:
                raise ValueError("Invalid project quote")
            prefix, handle, start, end = claim["id"].split(":")
            if prefix != "project-quote":
                raise ValueError("Unbound quote identity")
            ref = claim["quote_refs"][0]
            r = resolve(handle)
            if r["kind"] != "passage_window" or (int(start), int(end)) != (
                ref["start"],
                ref["end"],
            ):
                raise ValueError("Quote binding differs")
            window = next(
                w
                for w in r["data"]
                if w["passage_id"] == ref["passage_id"]
                and w["start"] <= ref["start"] < ref["end"] <= w["end"]
            )
            text = window["text"][
                ref["start"] - window["start"] : ref["end"] - window["start"]
            ]
            if claim["text"] != "Accepted source reports: “" + text + "”" or claim[
                "evidence_ids"
            ] != [window["evidence_id"]]:
                raise ValueError("Changed quote")
            segments = [
                dict(kind="text", text="Accepted source reports: “"),
                dict(
                    kind="quote", text=text, ref=ref, evidence_ids=claim["evidence_ids"]
                ),
                dict(kind="text", text="”"),
            ]
        else:
            ref = claim["value_refs"][0]
            r = resolve(ref["handle"])
            row = next(x for x in r["data"] if x["row_id"] == ref["row_id"])
            d = next(
                d
                for d in r["render_tables"]["project_detail"]["rows"]
                if d["record"]["id"] == row["row_id"]
            )
            row = row | {"detail": d}
            template = money_template(row, ref["ref"])
            value = row["values"]["amount"]
            if (
                claim["text"] != template.replace("{" + ref["ref"] + "}", value)
                or claim["evidence_ids"] != row["evidence_ids"]
            ):
                raise ValueError("Changed reported amount")
            # Documentary amounts are text values in the source table, not statistical cells.
            segments = [dict(kind="text", text=claim["text"])]
        claims.append(dict(claim_id=claim["id"], segments=segments))
    return dict(claims=claims)
