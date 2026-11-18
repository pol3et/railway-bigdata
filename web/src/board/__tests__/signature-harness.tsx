// Scripted client events from the real API recording, supplied by the browser test.
import React from 'react';
import {createRoot} from 'react-dom/client';
import {WorkspaceProvider, WorkspaceRoute, type WorkspaceServices} from '../WorkspaceProvider';
import {createRendererHost} from '../../widgets/host';
import {getThemeStore} from '../../design/theme-store';
import type {ShellPart, UserMessage, LayoutItem} from '../types';
import {AppShellFrame} from '../../shell/AppShellFrame';
import {reportRepository} from '../../reports/repository';

const root=createRoot(document.getElementById('root')!);
let received: {part:ShellPart;runId:string}[]=[];
let deliver: ((part:ShellPart,runId:string)=>void)|undefined;
let users:UserMessage[]=[],layout:LayoutItem[]=[],generation=0;
let title='Rail passengers · scripted motion check';
const renderer=createRendererHost({onSelect(){},onOpenMark(){}});
const reports={...reportRepository(),list:async()=>({schema_version:1 as const,next_cursor:null,items:[{
  report_id:'motion-proof',conversation_id:'motion-conversation',title,created_at:new Date().toISOString(),updated_at:new Date().toISOString(),
  status:'active' as const,running:false,report_version:1}]})};
const services:WorkspaceServices={readOnly:true,rendererHost:renderer,
  layoutRepository:{load:async()=>({report_version:0,layout}),save:async()=>({report_version:0,layout})},
  startReport:async()=>'',loadReport:async()=>({title,parts:received,userMessages:users}),
  subscribe:(_id,receive)=>{deliver=receive;return()=>{deliver=undefined;};}};
function mount(){root.render(<WorkspaceProvider value={services}><AppShellFrame pathname="/r/motion-proof" navigate={()=>{}} repository={reports}>
  <WorkspaceRoute key={++generation} reportId="motion-proof"/></AppShellFrame></WorkspaceProvider>);}
(window as any).motionProof={
  mount(messages:UserMessage[],heading?:string){received=[];layout=[];users=messages;if(heading)title=heading;mount();},
  emit(item:{part:ShellPart;runId:string}){received.push(item);deliver?.(item.part,item.runId);},
  reopen(){mount();},
  theme(theme:'light'|'dark'){getThemeStore().setTheme(theme);},
  connected:()=>!!deliver,
};
