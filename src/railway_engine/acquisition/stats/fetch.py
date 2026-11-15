"""Eurostat's bounded async protocol; every response uses R's capture gateway."""

import re
import time

from .adapter import item
from .parser import xml_root

BASE = "https://ec.europa.eu/eurostat/api/dissemination/1.0/async"


def fetch_complete(capture, ref, *, max_polls=30, poll_seconds=2):
    """capture(ref) returns verified registered bytes and their capture metadata."""
    result, data = capture(ref)
    if (
        not ref["item_key"].endswith(":data")
        or not ref["url"].startswith("https://ec.europa.eu/")
        or not data.lstrip().startswith(b"<")
    ):
        return result, data
    root = xml_root(data)
    queued = [x for x in root.iter() if x.tag.split("}")[-1] == "queued"]
    if len(queued) != 1:
        raise RuntimeError("EUROSTAT_EXTRACTION_ERROR")
    keys = [x.text for x in queued[0] if x.tag.split("}")[-1] == "id"]
    if len(keys) != 1 or not re.fullmatch(r"[a-zA-Z0-9-]{1,80}", keys[0] or ""):
        raise RuntimeError("EUROSTAT_ASYNC_KEY_INVALID")
    key = keys[0]
    for attempt in range(max_polls):
        status_ref = item(
            ref["item_key"] + ":status",
            BASE + "/status/" + key,
            media="application/xml",
        )
        _, status_bytes = capture(status_ref)
        statuses = [
            x.text
            for x in xml_root(status_bytes).iter()
            if x.tag.split("}")[-1] == "status" and not list(x)
        ]
        if len(statuses) != 1:
            raise RuntimeError("EUROSTAT_ASYNC_STATUS_INVALID")
        if statuses[0] == "AVAILABLE":
            return capture(
                item(
                    ref["item_key"], BASE + "/data/" + key, media=ref["expected_media"]
                )
            )
        if statuses[0] not in ("SUBMITTED", "PROCESSING"):
            raise RuntimeError("EUROSTAT_ASYNC_" + str(statuses[0]))
        if attempt + 1 < max_polls:
            time.sleep(poll_seconds)
    raise RuntimeError("EUROSTAT_ASYNC_TIMEOUT")
