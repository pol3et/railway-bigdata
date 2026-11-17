"""A2b turns this staged guard into a required pass when it removes the grammar."""
import ast
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason='A2b removes shared grammar imports and handler targets')
def test_statistics_foundation_has_no_shared_grammar_consumers():
    forbidden = {'resolve_request', 'subject_terms', 'RequestSlots', 'planning_definitions',
                 'literal_schema', 'bind_scope', 'statistics_request', 'native_subject'}
    findings = []
    for path in (ROOT / 'src/railway_engine').rglob('*.py'):
        # Remaining old skills must move under their own skill module in A2b.
        if 'skills' in path.parts and path.parent.name in ('explain_change', 'capabilities'):
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and any(alias.name in forbidden for alias in node.names):
                findings.append(f'{path.relative_to(ROOT)}:{node.lineno}')
            if isinstance(node, ast.Constant) and node.value == 'railway_engine.runtime.routing.statistics':
                findings.append(f'{path.relative_to(ROOT)}:{node.lineno}:handler')
    assert not findings, '\n'.join(findings)
