// Browser acceptance uses only existing VW/contract fixtures and a scripted HTTP route.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {Board} from '../Board';
import {createBoardStore} from '../store';
import type {WidgetPart} from '../types';
import {createRendererHost} from '../../widgets/host';
import {getThemeStore} from '../../design/theme-store';

const root=createRoot(document.getElementById('root')!);
const store=createBoardStore({reportId:'tile-fixture'});
const opened:unknown[]=[],edits:unknown[]=[];
const setTheme=getThemeStore().setTheme;
const host=createRendererHost({onSelect(){},onOpenMark:mark=>opened.push(mark),allowedPresets:()=>['line','bar','table'],
  onEdit:async action=>{
    edits.push(action);
    const reply=await fetch(`/api/widgets/${action.widget_id}/controls`,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(action)});
    if(!reply.ok)throw new Error('The view could not be changed.');
    store.getState().applyWidget(await reply.json());
  }});
function mount(widget:WidgetPart) {
  store.getState().applyWidget(widget);
  root.render(<main className="tiles-proof"><header><h1>Rail passenger traffic</h1><p>Existing development fixtures · no live source claim</p></header>
    <Board store={store} rendererHost={host}/></main>);
}
declare global {interface Window {tileProof:{mount:typeof mount;opened:unknown[];edits:unknown[];theme:typeof setTheme}}}
window.tileProof={mount,opened,edits,theme:setTheme};
