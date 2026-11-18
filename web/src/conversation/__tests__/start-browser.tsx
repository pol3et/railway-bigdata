// Offline browser fixture: real start page and shell, no model or live API.
import React from 'react';
import { createRoot } from 'react-dom/client';
import { Start } from '../Start';
import { AppShellFrame } from '../../shell/AppShellFrame';
import { WorkspaceProvider, type WorkspaceServices } from '../../board/WorkspaceProvider';
import type { ReportsRepository } from '../../shell/useReports';

const root = createRoot(document.getElementById('root')!);
const sent: string[] = [];
const services = { startReport: async (text: string) => { sent.push(text); return 'fixture'; } } as WorkspaceServices;
const repository = { list: async () => ({ items: [], next_cursor: null }) } as unknown as ReportsRepository;
const render = (key = 'first') => root.render(<AppShellFrame pathname="/" navigate={() => render('return')} repository={repository}>
  <WorkspaceProvider value={services}><Start key={key} /></WorkspaceProvider>
</AppShellFrame>);
declare global { interface Window { startHarness: { render: typeof render; sent: string[] } } }
window.startHarness = { render, sent };
render();
