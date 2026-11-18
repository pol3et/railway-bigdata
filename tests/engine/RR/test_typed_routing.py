from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from railway_engine.skills.registry import load_registry


def registry():
    value=load_registry()
    skills=dict(value.skills)
    skill=skills['statistics'];manifest=deepcopy(skill.manifest);manifest['status']='active'
    skills['statistics']=replace(skill,manifest=manifest)
    return SimpleNamespace(skills=skills,active={k:v for k,v in skills.items() if v.manifest['status']=='active'},digest=value.digest)


def request(text,**kwargs):
    return dict(message=dict(text=text),selection=[],answer_to=None,**kwargs)


@pytest.mark.parametrize('text',['help','undo','What sources support this?', 'Index to 2010', 'document:not-a-uuid'])
def test_free_text_is_never_a_typed_continuation(text):
    from railway_engine.skills.continuations import typed_selection
    assert typed_selection(request(text),registry=registry()) is None


def test_document_token_precedes_pending_edit_even_with_selection():
    from railway_engine.skills.continuations import typed_selection
    value=request('document:00000000-0000-0000-0000-000000000012')
    value.update(answer_to='pending',selection=[{'widget_id':'selected'}])
    result=typed_selection(value,registry=registry())
    assert result.skill.id=='document-question' and result.selected_by=='direct'


def test_pending_and_saved_chip_are_typed_and_have_no_classifier():
    from railway_engine.skills.continuations import typed_selection
    value=request('help');value['answer_to']='pending'
    result=typed_selection(value,registry=registry())
    assert result.skill.id=='widget-edit' and result.selected_by=='pending'
    result=typed_selection(dict(message=None,selection=[],answer_to=None,action={'kind':'apply_patch'}),registry=registry())
    assert result.skill.id=='statistics' and result.selected_by=='direct'
    assert result.entry()['classifier_used'] is False
