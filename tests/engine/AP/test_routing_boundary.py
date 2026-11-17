"""Language classification cannot re-enter through aliases or dynamic imports."""
import ast
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[3]
PREDICATES={'is_capability_question','is_source_question','is_document_question',
            'is_project_question','is_explanation'}
REMOVED_MODULES={'railway_engine.runtime.routing.widget_edit'}


def violations(source):
    tree=ast.parse(source)
    imported={'import_module','__import__'}
    for node in ast.walk(tree):
        if isinstance(node,ast.ImportFrom) and node.module=='importlib':
            imported.update(alias.asname or alias.name for alias in node.names if alias.name=='import_module')
    bad=[]
    for node in ast.walk(tree):
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name in PREDICATES:
            bad.append(node.lineno)
        if isinstance(node,ast.ImportFrom):
            removed_child = any(
                (node.module == 'railway_engine.runtime.routing' or node.level and node.module is None)
                and alias.name == 'widget_edit' for alias in node.names)
            selector = node.module == 'railway_engine.skills.selection' or node.level and node.module == 'selection'
            if (node.module in REMOVED_MODULES or removed_child
                    or any(alias.name in PREDICATES for alias in node.names)
                    or selector and any(alias.name in ('select','RULES','RULE_NAMES') for alias in node.names)):
                bad.append(node.lineno)
        if isinstance(node,ast.Import) and any(alias.name in REMOVED_MODULES for alias in node.names):
            bad.append(node.lineno)
        if isinstance(node,ast.Call):
            name=node.func.id if isinstance(node.func,ast.Name) else node.func.attr if isinstance(node.func,ast.Attribute) else None
            if name in PREDICATES:
                bad.append(node.lineno)
            if name in imported and node.args and isinstance(node.args[0],ast.Constant) and node.args[0].value in REMOVED_MODULES:
                bad.append(node.lineno)
    return sorted(set(bad))


@pytest.mark.parametrize('source',[
    'from railway_engine.skills.selection import select as decide',
    'from railway_engine.runtime.routing.capabilities import is_capability_question as decide',
    'import railway_engine.runtime.routing.widget_edit as edit',
    'from railway_engine.runtime.routing import widget_edit as edit',
    'from .selection import select as decide',
    'from . import widget_edit as edit',
    'from importlib import import_module as load\nload("railway_engine.runtime.routing.widget_edit")',
    'import importlib as loader\nloader.import_module("railway_engine.runtime.routing.widget_edit")',
    '__import__("railway_engine.runtime.routing.widget_edit")',
    'def is_explanation(text): return True',
])
def test_guard_detects_aliases_definitions_and_literal_dynamic_imports(source):
    assert violations(source)


def test_guard_does_not_treat_historical_comments_as_code():
    assert not violations('# is_explanation; import railway_engine.runtime.routing.widget_edit\nvalue="is_capability_question"')


def test_production_has_no_semantic_route_predicates_or_old_selector_imports():
    failures=[]
    for path in sorted((ROOT/'src/railway_engine').rglob('*.py')):
        for line in violations(path.read_text()): failures.append(f'{path.relative_to(ROOT)}:{line}')
    assert failures==[], '\n'.join(failures)
    selection=ast.parse((ROOT/'src/railway_engine/skills/selection.py').read_text())
    assert not any(isinstance(node,ast.Name) and node.id in ('RULES','RULE_NAMES') for node in ast.walk(selection))
    assert not (ROOT/'src/railway_engine/runtime/routing/widget_edit.py').exists()
