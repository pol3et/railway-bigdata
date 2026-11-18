// HTTP and SSE are scripted by the headless browser test; the app is production code.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {WorkspaceProvider,WorkspaceRoute} from '../../board/WorkspaceProvider';
import {AppShellFrame} from '../../shell/AppShellFrame';
import {createServices} from '../../stream/services';

createRoot(document.getElementById('root')!).render(
 <WorkspaceProvider value={createServices(()=>{})}>
  <AppShellFrame pathname="/r/livestream-report" navigate={()=>{}}>
   <WorkspaceRoute reportId="livestream-report"/>
  </AppShellFrame>
 </WorkspaceProvider>);
