// Full app surfaces, scripted HTTP by tests/engine/VW/test_a11y_browser.py.
import React,{useState} from 'react';
import {createRoot} from 'react-dom/client';
import {StreamProvider} from '../../stream/Provider';
import {WorkspaceRoute} from '../../board/WorkspaceProvider';
import {AppShellFrame} from '../AppShellFrame';
import {Start} from '../../conversation/Start';
import {getThemeStore} from '../../design/theme-store';
function App(){
 const [path,navigate]=useState(location.pathname);
 return <StreamProvider><AppShellFrame pathname={path} navigate={navigate}>
  {path.startsWith('/r/')?<WorkspaceRoute reportId="a11y-fixture"/>:<Start/>}
 </AppShellFrame></StreamProvider>;
}
Object.assign(window,{a11yProof:{theme:(theme:'light'|'dark')=>getThemeStore().setTheme(theme)}});
createRoot(document.getElementById('root')!).render(<App/>);
