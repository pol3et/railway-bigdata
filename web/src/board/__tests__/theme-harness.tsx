// Synthetic visual proof. No live railway data, API, model or retained PDF.
import React from 'react';
import { createRoot } from 'react-dom/client';
import './screens-harness';
import { EvidencePanel as Inspector } from '../../evidence/EvidencePanel';
import { PassageView, type DocumentInspection } from '../../evidence/PassageView';
import { themeTokens } from '../../widgets/theme';
import { THEME_BOOTSTRAP } from '../../design/theme-store';

const target = { run_id: '00000000-0000-4000-8000-000000000001', evidence_id: '00000000-0000-4000-8000-000000000002',
  passage_id: '00000000-0000-4000-8000-000000000003', read_handle: 'h_' + 'a'.repeat(32), start: 0, end: 28 };
const documentEntry = { target, resolution: { kind: 'passage', source: { title: 'Synthetic stored PDF', publisher_label: 'Test publisher' },
  artifact_sha: 'a'.repeat(64), quote_exact: 'A synthetic retained passage.', display: 'full', retention: 'original_bytes', strength: 'text_layer_verified',
  viewer_payload: { kind: 'document', image_sha_view: 'b'.repeat(64), locator: { page: 1, boxes_norm: [] } } } } as unknown as DocumentInspection;

const overlay = document.createElement('div'); document.body.append(overlay);
const root = createRoot(overlay);
const close = () => root.render(null);
const themeHarness = {
  bootstrap: THEME_BOOTSTRAP,
  tokens: () => themeTokens(document.querySelector('.vw-chart') ?? document.documentElement),
  inspector() {
    document.querySelector('.dock-slot')?.append(overlay);
    root.render(<Inspector onClose={close} data={{
      calculation: { formula: 'b - a', arguments: { from_period: '2010', to_period: '2012' } },
      captures: [{ publisher: 'Test publisher', title: 'Synthetic rail observations', artifact_available: true,
        captured_at: '2026-11-17T00:00:00Z', requested_uri: 'https://example.invalid/fixture', record_id: 'synthetic-record', reading_id: 'synthetic-reading', fetch_id: 'synthetic-fetch',
        observation: { metric: 'Passenger-kilometres', geo: 'Austria', period_key: '2012', value_num: '103', unit: 'MIO_PKM', status: 'observed' } }],
    }}/>);
  },
  document() { document.body.append(overlay);root.render(<PassageView entry={documentEntry} loadImage={() => new Promise(() => {})}/>); },
  close,
};
declare global { interface Window { themeHarness: typeof themeHarness } }
window.themeHarness = themeHarness;
