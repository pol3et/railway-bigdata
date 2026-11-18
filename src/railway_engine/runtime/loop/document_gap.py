"""Empty held-document lookup offers discovery, never automatic fetching."""


async def answer_for_empty_search(ports, ctx, search, widgets):
    import json
    from railway_engine.tools.web.offers import offer_search, ROOT
    from railway_engine.tools.web.provider import validate_query
    query = search['query']
    note = f'No matching readable passage is held for the document lookup “{query}”. No quotation, page reference or conclusion is asserted.'
    answer = dict(status='partial', reason=None, answer_type='coverage', claims=[], verdicts=[],
        coverage=[dict(scope='Documents', state='not_covered', detail=note, fetch_candidates=[])],
        widget_refs=list(widgets), limitations=[f'No readable held passage matches “{query[:120]}”.',
            'No quotation, page reference or conclusion is asserted.'], question=None, next_actions=[])
    # The zero-hit result was just checked. There are no numeric claims to
    # validate; discovery uses the public document query, never source text.
    try:
        envelope = validate_query(dict(query=query,
            preferred_domains=json.loads((ROOT/'config/web-search/domains.json').read_text())['domains'],
            start_date=search['date_from'], end_date=search['date_to']))
        offered = await offer_search(ports, ctx, answer, envelope, numbers_checked=True,
            retrieval_ok=True, passage_count=0, coverage_state='not_covered')
    except Exception:
        offered = None
    if offered:
        answer['next_actions'].append(dict(kind='search_web', label='Search the web for '+query,
            ref=offered['offer_id']))
    else:
        answer['limitations'].append('Consented web search is unavailable here. Supply a public report title or link so it can be added and checked.')
    return answer
