"""Same-window statistics receipts; content manifests exclude capture identity."""

import hashlib
from pathlib import Path
from uuid import UUID

from railway_engine.jobs.worker import JobError
from . import parser

MAX_INPUT_BYTES = 32 * 1024 * 1024
POLICY = 'statistics-group/1'


class StatisticsGrouping:
    def __init__(self, spec, source_id):
        from .adapter import StatisticsAdapter

        self.spec, self.source_id = spec, str(UUID(str(source_id)))
        datasets = spec.get('datasets', [])
        allowed = {'sza0016'} if spec.get('source_key') == 'ksh-statistics' else {'rail_pa_total', 'rail_pa_quartal'}
        if (spec.get('source_key') not in {'ksh-statistics', 'eurostat-statistics'}
                or not datasets or len(set(datasets)) != len(datasets) or not set(datasets) <= allowed):
            raise JobError('GROUP_SPEC_INVALID')
        self.datasets = sorted(datasets)
        try:
            self.expected = {i['item_key']: i for i in StatisticsAdapter(source_id).discover(None, spec, None)}
        except (KeyError, TypeError, ValueError) as exc:
            raise JobError('GROUP_SPEC_INVALID') from exc
        self.spec_digest = parser.digest({'requests': self.expected, 'policy': POLICY})

    def validate_inputs(self, dataset, inputs):
        try:
            if dataset not in self.datasets or set(inputs) != set(self.slots(dataset)):
                raise parser.SchemaDrift('Missing group inputs')
            if any(not data for data in inputs.values()):
                raise parser.SchemaDrift('Empty group input')
            if any(len(data) > MAX_INPUT_BYTES for data in inputs.values()):
                raise JobError('GROUP_INPUT_TOO_LARGE')
            data = inputs['data']
            if data.lstrip().startswith(b'<'):
                raise JobError('GROUP_DATA_NOT_READY')
            batch = parser.parse_bytes(data, dataset)
            if dataset == 'sza0016':
                return batch
            toc = parser.read_toc(inputs['toc'])
            if dataset not in toc or not parser.reconcile(batch, toc[dataset]['values'])['matches']:
                raise parser.SchemaDrift('TOC count mismatch')
            parser.structure_codes(inputs['structure'], dataset)
            root = parser.xml_root(inputs['structure'])
            local = lambda node: node.tag.split('}')[-1]
            ds = next(n for n in root.iter() if local(n) == 'DataStructure' and n.get('id', '').lower() == dataset)
            for dimension in (n for n in ds.iter() if local(n) == 'Dimension'):
                refs = [r for e in dimension.iter() if local(e) == 'Enumeration'
                        for r in e if local(r) == 'Ref']
                if len(refs) != 1:
                    raise parser.SchemaDrift('Unresolved dimension enumeration')
                ref = refs[0]
                lists = [n for n in root.iter() if local(n) == 'Codelist'
                         and n.get('id') == ref.get('id')
                         and all(not ref.get(k) or n.get(k) == ref.get(k) for k in ('agencyID', 'version'))]
                if len(lists) != 1:
                    raise parser.SchemaDrift('Missing or ambiguous referenced code list')
                codes = {n.get('id') for n in lists[0] if local(n) == 'Code'}
                if not codes or any(c.dimensions[dimension.get('id')] not in codes for c in batch.cells):
                    raise parser.SchemaDrift('Data code not in retained code list')
            return batch
        except (parser.SchemaDrift, KeyError, StopIteration) as exc:
            raise JobError('SOURCE_SCHEMA_CHANGED') from exc

    @staticmethod
    def slots(dataset):
        return ('data',) if dataset == 'sza0016' else ('data', 'toc', 'structure')

    def manifest(self, dataset, hashes):
        from railway_engine.storage.manifests import validate_manifest

        if dataset not in self.datasets or set(hashes) != set(self.slots(dataset)):
            raise JobError('GROUP_SPEC_INVALID')
        roles = [(hashes['data'], 'data')]
        if dataset != 'sza0016':
            roles += [(hashes['toc'], 'structure'), (hashes['structure'], 'structure'), (hashes['structure'], 'codes')]
        body = dict(version=1, inputs=[dict(sha256=sha, role=role, version='sha256:' + sha, member_path=None)
                                      for sha, role in sorted(set(roles))], parent_manifests=[], recipe={
            'processor_key': 'acq.stats_parse@1', 'processor_version': parser.VERSION,
            'code_sha256': hashlib.sha256(Path(parser.__file__).read_bytes()).hexdigest(),
            'models': [], 'pages': [], 'settings': {
                'dataset': dataset, 'source_id': self.source_id,
                'base_config_digest': parser.configuration_digest(dataset),
                'grouping_policy': POLICY, 'spec_digest': self.spec_digest,
            },
        })
        validate_manifest('input_manifest', body)
        return body
