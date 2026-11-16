"""Synthetic immutable windows only; evpub-backed DB fixtures wait for stage 2."""
from copy import deepcopy
from hashlib import sha256
import time
from uuid import uuid4
import pytest


TEXT = '🚆 Cafe\u0301: the quoted audit words remain exact.'


@pytest.fixture
def window():
    return dict(passage_id=str(uuid4()), document_id=str(uuid4()), page=3, text=TEXT,
                untrusted=True, instruction_like_text=False, start=0, end=len(TEXT), next_offset=None,
                extraction='parsed', strength='text_layer_verified', evidence_id=str(uuid4()),
                retention='original_bytes', display='full', heading_path=['Costs'], language='de',
                locator=dict(page=3, page_size_pt=dict(width=600,height=800), boxes_pt=[[60,80,300,160]],
                             boxes_norm=[[.1,.1,.5,.2]], char_offsets=dict(start=0,end=len(TEXT)),
                             selector=dict(selector_type='pdf_span',page=3,bbox=[60,80,300,160],bbox_norm=[.1,.1,.5,.2],
                                           char_start=0,char_end=len(TEXT),quote=TEXT,prefix='',suffix='',text_sha=sha256(TEXT.encode()).hexdigest())))


@pytest.fixture
def stored(window):
    return dict(handle='h_read',kind='passage_window',data=[deepcopy(window)],row_count=1,
                evidence_manifest_sha='a'*64,source_asof='2026-11-16T00:00:00Z',
                render_tables=dict(manifest_handle='h_manifest',evidence_manifest_sha='a'*64,task_id=str(uuid4())))


@pytest.fixture
def search_args():
    return dict(query='overrun',document_id=None,project_id=None,language=None,doc_type=None,
                date_from=None,date_to=None,limit=8,cursor=None,as_of=None)


@pytest.fixture
def hit(window):
    return {k:window[k] for k in ('passage_id','document_id','page','strength','evidence_id','retention','display','heading_path','language')} | dict(
        title='Synthetic audit',issuer='Synthetic public body',issued_date=None,snippet=window['text'][:240],
        bbox_norm=[.1,.1,.5,.2],keyword_engine='builtin')


@pytest.fixture
def draft(window):
    return dict(status='completed',reason=None,answer_type='passage',claims=[dict(id='c1',text='{q1}',relation='quoted',
        evidence_ids=[window['evidence_id']],value_refs=[],quote_refs=[dict(ref='q1',passage_id=window['passage_id'],start=0,end=window['end'])],
        corroborated_by=[],independence=None)],verdicts=[],coverage=[],widget_refs=[],limitations=[],question=None,next_actions=[])


class FixedEncoder:
    def __init__(self, root): pass
    def encode(self, texts): return [[1.] + [0.] * 1023 for _ in texts]


class SlowEncoder:
    def __init__(self, root): pass
    def encode(self, texts):
        time.sleep(30)
        return [[1.] + [0.] * 1023 for _ in texts]
