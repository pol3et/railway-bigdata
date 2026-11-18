import React from 'react';
import {createRoot} from 'react-dom/client';
import {StreamProvider} from '../stream/Provider';
import {WorkspaceRoute} from '../board/WorkspaceProvider';
import {getThemeStore} from '../design/theme-store';
declare global {interface Window {evidenceProof:{theme:(theme:'light'|'dark')=>void}}}
window.evidenceProof={theme:theme=>getThemeStore().setTheme(theme)};
const reportId=new URL(location.href).searchParams.get('report')??'evidence-fixture';
createRoot(document.getElementById('root')!).render(<StreamProvider><WorkspaceRoute reportId={reportId}/></StreamProvider>);
