/* Browser proof entrypoint. Bundled only by tests/engine/WS/proof.py. */
import React from 'react';
import {createRoot} from 'react-dom/client';
import {Answer} from '../conversation/cards/Answer';
import {createServices} from './services';

async function main(){
  const f=await(await fetch('/fixture')).json();
  // Real service callbacks read the real snapshot and use the same API as the app.
  const services=createServices(()=>{});
  await services.loadReport(f.report_id);
  createRoot(document.getElementById('root')!).render(<React.StrictMode><h1>Synthetic recorded explanation</h1>
    <Answer answer={f.client_answer} display={f.display} reportId={f.report_id}
      onReadWebSearch={services.onReadWebSearch} onWebSearch={services.onWebSearch} onKeepLead={services.onKeepLead}/></React.StrictMode>);
}
void main();
