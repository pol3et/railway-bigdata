"""Read-only provenance for one explicitly selected, current saved widget."""
import asyncio
from copy import deepcopy
import json
import re

from .ports import TurnFailure


def is_source_question(text):
    return bool(re.fullmatch(r'(?:what|which) sources? (?:support|supports) (?:this|the) (?:comparison|chart|widget)\??', text.strip(), re.I))


def source_data(capture):
    return dict(source_id=capture['fetch_id'], evidence_id=capture['evidence_id'], kind='table_cell',
        title=capture['title'], publisher=capture['publisher'], edition_ref=capture['edition_id'],
        known_from=capture['known_from'].replace('+00:00','Z'),
        locator=dict(page=None,page_size_pt=None,boxes_pt=[],boxes_norm=[],char_offsets={'start':0,'end':0},selector=deepcopy(capture['selector'])),
        retention=capture['retention'],display='full',strength=capture['strength'],publisher_url=capture['requested_uri'],flags=[],role='observation')


async def selected_sources(ports, request, context):
    selected=request['selection']
    if len(selected)!=1 or selected[0].get('kind')!='widget':
        raise TurnFailure('INVALID_ARGUMENT','Select one saved widget to inspect its sources.')
    pin=selected[0]
    full=await ports.widget(context,pin['widget_id'],None)
    if (not full['ok'] or full['spec']['version']!=pin['version']
            or full['presentation']['render_hash']!=pin['render_hash']):
        raise TurnFailure('STALE_VERSION','Select the current saved widget before inspecting its sources.')
    ctx=await ports.record(context,1,'snapshot',{})
    await ports.freeze(ctx,widget_ref={k:pin[k] for k in ('widget_id','version','render_hash')})
    # Resume the saved result's evidence, never search for replacement captures.
    result=await asyncio.to_thread(ports.result,ctx,full['spec']['sources'][0]['handle'])
    captures=result['render_tables'].get('captures',[])
    if not captures:
        raise TurnFailure('NO_EVIDENCE','This widget has no retained statistics capture metadata.')
    lines=[]
    seen=set()
    for c in captures:
        identity=(c['fetch_id'],c['artifact_sha'])
        if identity not in seen:
            seen.add(identity)
            lines.extend([f"Publisher: {c['publisher']}; dataset: {c['title']}.",
                f"Capture: {c['fetch_id']}; SHA-256: {c['artifact_sha']}."])
            # The full publisher link is also carried by the source card.
            if len(c['requested_uri'])<=200:
                lines.append(c['requested_uri'])
        selector=c['selector']
        lines.append('Cell: '+json.dumps(selector.get('key',{}),sort_keys=True,ensure_ascii=False)+'; column: '+selector.get('column','')+'.')
    if len(lines)>100 or any(len(line)>200 for line in lines):
        raise TurnFailure('UNSUPPORTED_FEATURE','This source list is too large for chat. Open Values and sources on the selected widget.')
    ports.check()
    return captures, lines, dict(widget_id=pin['widget_id'],version=pin['version'])
