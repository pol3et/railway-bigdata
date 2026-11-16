'use client';
import React, { useEffect, useMemo, useState } from 'react';
import { WorkspaceProvider } from '../board/WorkspaceProvider';
import { createServices } from './services';
import { Inspector } from './Inspector';
import type { Inspection } from './types';
export function ModelNotice({text}:{text:string}){
  return text ? <p role="status" aria-label="Model mode" style={{position:'fixed',left:64,bottom:8,zIndex:90,margin:0,padding:'6px 10px',background:'#fff3cd',color:'#503d00',borderRadius:6,fontSize:12}}>{text}</p> : null;
}
export function StreamProvider({children}:{children:React.ReactNode}){
  const [inspection,setInspection]=useState<Inspection>();
  const [notice,setNotice]=useState('');
  useEffect(()=>{const controller=new AbortController();
    void fetch('/api/configuration',{signal:controller.signal}).then(r=>r.ok?r.json():{}).then((c:{model_notice?:string})=>setNotice(c.model_notice??'')).catch(()=>{});
    return ()=>controller.abort();},[]);
  const services=useMemo(()=>createServices(setInspection),[]);
  return <WorkspaceProvider value={services}>{children}<ModelNotice text={notice}/>{inspection&&<Inspector data={inspection} onClose={()=>setInspection(undefined)}/>}</WorkspaceProvider>;
}
