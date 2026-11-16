"""A project table displays individually reported documentary values."""

from railway_engine.calculations import CalculationError

TITLE = "Accepted project sources; individual amounts"


def check_project_table(full, result):
    if not full["ok"]:
        return
    if full["spec"]["title"] != TITLE or full["spec"]["view"]["preset"] != "table":
        raise CalculationError(
            "INVALID_ARGUMENT", "Project sources require the checked source table."
        )
    expected = {
        r["row_id"]: {k: v for k, v in r.items() if k != "detail"}
        for r in result["data"]
    }
    rows = full["execution"]["table"]
    if len(rows) != len(expected) or any(r != expected.get(r["row_id"]) for r in rows):
        raise CalculationError(
            "INVALID_ARGUMENT", "Source table differs from frozen project rows."
        )
