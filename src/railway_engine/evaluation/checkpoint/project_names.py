"""Human project names, with exact-title aliases checked against retained captures."""
from copy import deepcopy
import csv
import io
import json
import re

from labelling.source_context import capture_path

# Editorial aliases of publisher titles, not inferred entity matches.
# Resolution checks the complete captured CSV before issuing a question.
TITLE_NAMES = {
    'High speed electric mobility across Europe': 'the High speed electric mobility across Europe project',
    'BioLNG EuroNet': 'the BioLNG EuroNet project',
    'Convergence of DSNA and COOPANS ATM Systems step 1B (CODACAS 1B) - Cohesion part':
        'the CODACAS 1B air-traffic systems convergence (cohesion part)',
    'Highly Efficient Green Operations': 'the HERON project (Highly Efficient Green Operations)',
    'Cross-border link of the “Athus-Meuse” railway line': 'the cross-border Athus–Meuse railway link',
    'Study to upgrade the railway infrastructure in the Ottignies and Namur railway stations':
        'the study to upgrade Ottignies and Namur railway stations',
}


def project_name(title):
    return TITLE_NAMES.get(title, f'the “{title}” project')


def repair_projects(bundle, context, raw_roots):
    """Create v3 drafts only from issued v2 projects, keeping captured bytes.

    The old code selects the existing row. The new name must resolve to exactly
    one row in the entire capture, not merely the six displayed evidence cards.
    Unknown duplicate titles fail closed for an explicit disambiguated alias.
    """
    repaired, resolutions, captures = [], [], {}
    for item in bundle['review_bundle']['items']:
        draft = deepcopy(item['payload']['data'])
        if draft['category'] != 'project_verdict':
            continue
        if draft['case_version'] != 2:
            raise ValueError('project name repair requires the issued version 2')
        candidates = []
        for entry in bundle['evidence']:
            info = context.get('entries', {}).get(entry['evidence_id'], {})
            if entry['group_id'] != draft['group_id'] or info.get('artifact_sha256') != entry['artifact_sha256']:
                continue
            fields = {k:v for k,v,_ in (info.get('excerpt') or {}).get('fields', [])}
            old_names = [fields.get(k) for k in ('PROJECT_NUMBER','PROJECT_ACRONYM','PROJECT_TITLE')]
            if any(name and re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', draft['question']) for name in old_names):
                candidates.append((entry, fields))
        if len(candidates) != 1:
            raise ValueError('old project question must identify one captured record')
        entry, fields = candidates[0]
        sha = entry['artifact_sha256']
        locator = json.loads(entry['locator'])
        if sha not in captures:
            path = capture_path(raw_roots, sha)
            if path is None:
                raise ValueError('verified project capture is unavailable')
            text = path.read_bytes().decode(locator.get('encoding') or 'utf-8-sig')
            delimiter = ';' if text.split('\n', 1)[0].count(';') > text.split('\n', 1)[0].count(',') else ','
            captures[sha] = list(csv.DictReader(io.StringIO(text), delimiter=delimiter))
        rows = captures[sha]
        key = locator.get('key') or {}
        matched = [r for r in rows if key and all(r.get(k) == v for k,v in key.items())]
        if len(matched) != 1:
            raise ValueError('project capture locator is ambiguous or absent')
        title = matched[0].get('PROJECT_TITLE', '').strip()
        if not title or title != fields.get('PROJECT_TITLE'):
            raise ValueError('project title differs from the captured row')
        name = project_name(title)
        matches = [r for r in rows if r.get('PROJECT_TITLE') and project_name(r['PROJECT_TITLE'].strip()) == name]
        if len(matches) != 1:
            raise ValueError('project title/name is ambiguous in the capture; disambiguation required')
        question = f'Does the EU contribution alone show that {name} was delivered within its original budget?'
        codes = [matched[0].get(k) for k in ('PROJECT_NUMBER','PROJECT_ACRONYM')]
        if any(code and code in question for code in codes) or re.search(r'\b\d{2,4}-[A-Z]{2}-[A-Z0-9-]+\b', question):
            raise ValueError('project question must not contain a project code')
        draft.update(question=question, case_version=3)
        repaired.append(draft)
        resolutions.append(dict(case_id=draft['case_id'], title=title, name=name, question=question,
            artifact_sha256=sha, evidence_id=entry['evidence_id'], record_id=entry['record_id'],
            locator=locator, matched_rows=len(matches), capture_rows=len(rows),
            method='documented exact-title alias' if title in TITLE_NAMES else 'exact title'))
    return repaired, resolutions
