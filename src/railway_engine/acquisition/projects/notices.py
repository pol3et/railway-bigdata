"""Only current eForms publications explicitly mentioning the example project."""

import re

from .feeds import xml_root
from .portfolio import Record, identity, money

CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
NS = {"cbc": CBC, "cac": CAC}


class UnsupportedNotice(ValueError):
    pass


def parse_notice(data, sha, source_id):
    root = xml_root(data)
    custom = root.findtext("cbc:CustomizationID", default="", namespaces=NS)
    if (
        not root.tag.startswith("{urn:oasis:names:specification:ubl:schema:xsd:")
        or "eforms" not in custom.lower()
    ):
        raise UnsupportedNotice("Only current eForms notices are accepted")
    parents = {child: parent for parent in root.iter() for child in parent}

    def xpath(node):
        segments = []
        while node is not None:
            uri, local = (
                node.tag[1:].split("}", 1)
                if node.tag.startswith("{")
                else ("", node.tag)
            )
            parent = parents.get(node)
            siblings = (
                [x for x in parent if x.tag == node.tag]
                if parent is not None
                else [node]
            )
            segments.append(
                f"*[local-name()='{local}' and namespace-uri()='{uri}'][{siblings.index(node) + 1}]"
            )
            node = parent
        return "/" + "/".join(reversed(segments))

    project_text = " ".join(
        " ".join(e.itertext()) for e in root.findall(".//cac:ProcurementProject", NS)
    )
    if not re.search(
        r"\b(koralmbahn|koralmtunnel|koralm railway|koralm tunnel)\b",
        project_text,
        re.IGNORECASE,
    ):
        return
    notice = root.findtext("cbc:ID", default="", namespaces=NS)
    if not notice:
        raise UnsupportedNotice("Notice identity missing")
    eid = identity(source_id, "notice", notice)

    def rec(table, key, body, path, fixed=None):
        return Record(
            table,
            f"notice:{notice}:{key}",
            dict(id=fixed or identity(source_id, sha, key), **body),
            {
                "selector_type": "xpath",
                "path": path,
                "namespaces": {},
                "attribute": None,
                "quote": None,
            },
            sha,
            "eforms",
        )

    yield rec(
        "entity.entity",
        "identity",
        {
            "entity_type": "contract",
            "origin_source_id": source_id,
            "native_namespace": "TED:notice",
            "native_key": notice,
        },
        xpath(root.find("cbc:ID", NS)),
        eid,
    )
    yield rec(
        "entity.entity_identifier",
        "identifier",
        {
            "entity_id": eid,
            "scheme": "notice_id",
            "namespace": "TED",
            "value": notice,
            "valid_period": None,
            "assignment_status": "reported",
        },
        xpath(root.find("cbc:ID", NS)),
    )
    identifiers = [
        (
            ".//{http://data.europa.eu/p27/eforms-ubl-extension-basic-components/1}NoticePublicationID",
            "publication_number",
        ),
        ("cbc:ContractFolderID", "procedure_id"),
    ]
    for path, scheme in identifiers:
        for index, node in enumerate(root.findall(path, NS)):
            value = (node.text or "").strip()
            if not value:
                continue
            yield rec(
                "entity.entity_identifier",
                f"{scheme}:{index}",
                {
                    "entity_id": eid,
                    "scheme": scheme,
                    "namespace": "TED",
                    "value": value,
                    "valid_period": None,
                    "assignment_status": "reported",
                },
                xpath(node),
            )
    # Notice-scoped identity is deliberately not linked to a CINEA grant/project.
    paths = [
        (".//cac:LegalMonetaryTotal/cbc:PayableAmount", "award_value"),
        (".//cac:RequestedTenderTotal/cbc:EstimatedOverallContractAmount", "budget"),
    ]
    for path, kind in paths:
        for index, node in enumerate(root.findall(path, NS)):
            currency = node.get("currencyID", "")
            if not re.fullmatch("[A-Z]{3}", currency):
                raise UnsupportedNotice("Published currency missing")
            body = money(
                (node.text or "").strip(),
                context=eid,
                grain="contract",
                field=path,
                currency=currency,
                currency_source="published",
                kind=kind,
            )
            body["contract_id"] = eid
            yield rec("fact.money_flow", f"{kind}:{index}", body, xpath(node))


def search_page(response, *, page, limit=250):
    """A successful empty result is distinct from an endpoint/schema failure."""
    from .seeds import item_ref

    if (
        not isinstance(response, dict)
        or response.get("timedOut") is True
        or not isinstance(response.get("notices"), list)
    ):
        raise ValueError("TED search schema changed")
    total = response.get("totalNoticeCount")
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        raise ValueError("TED total missing")
    result = []
    for notice in response["notices"]:
        number = notice.get("publication-number")
        if not isinstance(number, str) or not re.fullmatch(
            r"[0-9]{1,8}-[0-9]{4}", number
        ):
            raise ValueError("Invalid publication number")
        subtype = notice.get("notice-subtype")
        if subtype is None:
            continue  # legacy format, never fetch it
        if not isinstance(subtype, str) or not re.fullmatch(
            r"[A-Z]?[0-9]{1,2}", subtype
        ):
            raise ValueError("Unknown notice subtype")
        result.append(
            item_ref(
                {
                    "id": number,
                    "url": f"https://ted.europa.eu/en/notice/{number}/xml",
                    "expected_media": "application/xml",
                }
            )
        )
    if not response["notices"] and (page - 1) * limit < total:
        raise ValueError("Incomplete TED page")
    return result, page * limit < total
