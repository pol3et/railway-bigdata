// The browser test supplies recorded HTTP/SSE responses. All runtime state is production code.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {WorkspaceProvider,WorkspaceRoute} from '../../board/WorkspaceProvider';
import {AppShellFrame} from '../../shell/AppShellFrame';
import {createServices} from '../../stream/services';

const root=createRoot(document.getElementById('root')!);
root.render(<WorkspaceProvider value={createServices(()=>{})}><AppShellFrame pathname="/r/failed-report" navigate={()=>{}}>
 <WorkspaceRoute reportId="failed-report"/>
</AppShellFrame></WorkspaceProvider>);
