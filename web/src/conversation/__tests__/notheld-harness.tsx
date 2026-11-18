// The browser supplies recorded HTTP/SSE; all service, store and rendering code is production.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {WorkspaceProvider,WorkspaceRoute} from '../../board/WorkspaceProvider';
import {AppShellFrame} from '../../shell/AppShellFrame';
import {createServices} from '../../stream/services';

createRoot(document.getElementById('root')!).render(
 <WorkspaceProvider value={createServices(()=>{})}><AppShellFrame pathname="/r/notheld-report" navigate={()=>{}}>
  <WorkspaceRoute reportId="notheld-report"/>
 </AppShellFrame></WorkspaceProvider>);
