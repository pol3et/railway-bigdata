"""Versioned output normalization, independent of expected targets and rubrics."""
from copy import deepcopy
from datetime import date
from fractions import Fraction
from pathlib import Path
from uuid import UUID
from railway_engine.review import canonical, digest
from .contracts import load_json, validate, ROOT

def provenance(entry):
    return {k:entry.get(k) for k in ('record_id','passage_id','evidence_id','locator')}

def typed_fact(value, index):
    keys=('kind','subject_id','measure_id','period','unit','value')
    if not isinstance(value,dict) or any(not isinstance(value.get(k),str) or not value[k] for k in keys):
        raise ValueError('incomplete typed fact')
    if value['kind']=='decimal':Fraction(value['value'])
    elif value['kind']=='date':date.fromisoformat(value['value'])
    elif value['kind']=='entity':UUID(value['value'])
    else:raise ValueError('unknown fact kind')
    if not value.get('provenance'):raise ValueError('unbound fact')
    return dict({k:value[k] for k in keys},provenance=[provenance(p) for p in value['provenance']],claim_index=index)

class FrozenResolver:
    """Read exact quote text from selected immutable evidence; never parse prose numbers."""
    def __init__(self, entries, *, value_resolver=None):
        self.entries=list(entries);self.value_resolver=value_resolver
    def value(self, ref):
        if self.value_resolver is None:raise ValueError('no typed value resolver')
        return self.value_resolver(ref)
    def evidence(self, ident):
        rows=[e for e in self.entries if e['evidence_id']==ident]
        if len(rows)!=1:raise ValueError('ambiguous or missing evidence')
        return rows[0]
    def quote_text(self, ref):
        rows=[e for e in self.entries if e['passage_id']==ref['passage_id']]
        if len(rows)!=1:raise ValueError('ambiguous or missing passage')
        entry=rows[0];body=load_json(entry['content']);text=body.get('text')
        start,end=ref['start'],ref['end']
        if not isinstance(text,str) or type(start) is not int or type(end) is not int or not 0<=start<end<=len(text) or end-start>1500:
            raise ValueError('invalid code-point quote window')
        return dict(text=text[start:end],passage_id=ref['passage_id'],start=start,end=end,offset_unit='unicode_code_point')
    def quote(self, ref):
        self.quote_text(ref)
        # Current published passage records carry text, not an authoritative
        # numeric/date/entity binding. Do not fabricate one from prose or gold.
        return []

def normalize_outcome(row, *, resolver, capability):
    trial_keys=load_json(ROOT/'contracts/schema/evaluation-run.schema.json')['required']
    trial={k:row[k] for k in trial_keys}
    facts=[];evidence={};quotes={};missing=False
    answer=deepcopy(row.get('answer'))
    if answer is not None:validate('answer',answer)
    for index,claim in enumerate((answer or {}).get('claims',[])):
        for ident in claim['evidence_ids']:
            try:evidence[ident]=dict(provenance(resolver.evidence(ident)),facts=[])
            except (LookupError,ValueError,TypeError,AttributeError):missing=True
        for ref in claim['value_refs']:
            try:
                fact=typed_fact(resolver.value(ref),index);facts.append(fact)
                evidence[canonical(ref)]=dict(record_id=None,passage_id=None,evidence_id=None,locator=None,facts=[fact])
            except (LookupError,ValueError,TypeError,AttributeError,ZeroDivisionError):missing=True
        for ref in claim['quote_refs']:
            resolved=dict(text=None,passage_id=ref['passage_id'],start=ref['start'],end=ref['end'],offset_unit='unicode_code_point',facts=[])
            try:
                resolved.update(resolver.quote_text(ref))
                cells=resolver.quote(ref)
                if not cells:missing=True
                for cell in cells:
                    fact=typed_fact(cell,index);facts.append(fact);resolved['facts'].append(fact)
            except (LookupError,ValueError,TypeError,AttributeError,ZeroDivisionError):missing=True
            quotes[canonical(ref)]=resolved
    envelope=dict(schema_version='railway-evaluation-outcome-v1',trial=trial,answer=answer,answer_sha256=digest(answer),
        facts=facts,resolved_evidence=evidence,resolved_quotes=quotes,effects=deepcopy(row.get('effects')),route=row.get('route'),
        retrieved_passage_ids=row.get('retrieved_passage_ids'),capability=capability,
        failure_stage='BOUND_TARGET_UNAVAILABLE' if missing else row.get('reason') if row['outcome']!='completed' else None,
        adapter_sha256=digest(Path(__file__).read_text()))
    validate('evaluation-outcome',envelope)
    return envelope

class OutcomeResolver:
    def __init__(self, envelope):
        validate('evaluation-outcome',envelope)
        if digest(envelope['answer'])!=envelope['answer_sha256']:raise ValueError('changed outcome answer')
        self.envelope=envelope
    def value(self,ref):
        cells=self.envelope['resolved_evidence'].get(canonical(ref),{}).get('facts',[])
        return cells[0] if len(cells)==1 else None
    def evidence(self,ident):return self.envelope['resolved_evidence'].get(ident)
    def quote(self,ref):return self.envelope['resolved_quotes'].get(canonical(ref),{}).get('facts',[])
    def quote_text(self,ref):return self.envelope['resolved_quotes'][canonical(ref)]
