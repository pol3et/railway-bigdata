// Headless integration entry point; transport is the real FastAPI report router over test SQL.
import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { AppShellFrame } from '../AppShellFrame';
import { WorkspaceProvider, WorkspaceRoute } from '../../board/WorkspaceProvider';
import { Start } from '../../conversation/Start';
import { createServices } from '../../stream/services';

const services = createServices(() => {});
function Harness() {
  const [pathname, setPathname] = useState(window.location.pathname);
  const navigate = (path: string) => { window.history.pushState({}, '', path); setPathname(path); };
  useEffect(() => { const update = () => setPathname(window.location.pathname);
    window.addEventListener('popstate', update); return () => window.removeEventListener('popstate', update); }, []);
  const reportId = pathname.startsWith('/r/') ? decodeURIComponent(pathname.slice(3)) : undefined;
  return <WorkspaceProvider value={services}><AppShellFrame pathname={pathname} navigate={navigate}>
    {reportId ? <WorkspaceRoute key={reportId} reportId={reportId} /> : <Start />}
  </AppShellFrame></WorkspaceProvider>;
}
createRoot(document.getElementById('root')!).render(<Harness />);
