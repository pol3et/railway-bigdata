"""Small bounded RSS/Atom prefilter. No model, crawler, or article fetching."""

import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree as ET

from .portfolio import identity


def xml_root(data):
    if len(data) > 25 * 1024 * 1024 or re.search(
        rb"<!\s*(DOCTYPE|ENTITY)", data, re.IGNORECASE
    ):
        raise ValueError("Unsafe or oversized XML")

    class SafeTree(ET.TreeBuilder):
        def doctype(self, *args):
            raise ValueError("XML document types are forbidden")

    return ET.fromstring(data, parser=ET.XMLParser(target=SafeTree()))


def canonical_url(url):
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        raise ValueError("Invalid public URL")
    query = [
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid")
    ]
    return urlunsplit(
        (p.scheme.lower(), p.netloc.lower(), p.path or "/", urlencode(query), "")
    )


def timestamp(value):
    if not value:
        return None
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        try:
            result = parsedate_to_datetime(value)
        except (ValueError, TypeError):
            return None
    if result.tzinfo is None:
        return None
    return result.astimezone(UTC)


def candidates(data, *, feed_url, keywords, window, rail_specific=False):
    root = xml_root(data)
    if root.tag.split("}")[-1] not in ("rss", "feed", "RDF"):
        raise ValueError("Unknown feed format")
    selected = {}
    start = timestamp(window["from"]) if window else None
    end = timestamp(window["to"]) if window else None
    if window and (start is None or end is None or start >= end):
        raise ValueError("Invalid feed window")
    for index, item in enumerate(
        x for x in root.iter() if x.tag.split("}")[-1] in ("item", "entry")
    ):
        if index >= 1000:
            raise ValueError("Feed item limit")
        values = {x.tag.split("}")[-1]: "".join(x.itertext()) for x in item}
        title = values.get("title", "")
        snippet = values.get("description", values.get("summary", ""))
        if not rail_specific and not any(
            k.casefold() in (title + " " + snippet).casefold() for k in keywords
        ):
            continue
        published = timestamp(
            values.get("pubDate", values.get("published", values.get("updated", "")))
        )
        if window and (published is None or not start <= published < end):
            continue
        url = values.get("link", "")
        for link in item:
            if (
                link.tag.split("}")[-1] == "link"
                and link.get("rel", "alternate") == "alternate"
                and link.get("href")
            ):
                url = link.get("href")
                break
        if not url:
            continue
        try:
            url = canonical_url(urljoin(feed_url, url))
        except ValueError:
            continue
        selected[url] = {
            "link_id": identity("news-candidate", url),
            "url": url,
            "host": urlsplit(url).hostname,
            "origin": "registry_candidate",
            "found_in_artifact_sha": None,
            "found_in_record_id": None,
            "locator": {
                "feed_url": feed_url,
                "title": title,
                "snippet": snippet,
                "published_at": published.isoformat() if published else None,
            },
        }
    return [selected[k] for k in sorted(selected)]
