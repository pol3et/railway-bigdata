'use client';
import React, { useEffect, useMemo, useState } from 'react';
import { WorkspaceProvider } from '../board/WorkspaceProvider';
import { createServices } from './services';
import { EvidenceContext } from '../evidence/context';
import type { Inspection } from './types';
export function ModelNotice({text}:{text:string}){
  return text ? <p role="status" aria-label="Model mode" className="model-notice">{text}</p> : null;
}
export function StreamProvider({children}:{children:React.ReactNode}){
  const [inspection,setInspection]=useState<Inspection>();
  const [notice,setNotice]=useState('');
  useEffect(()=>{const controller=new AbortController();
    void fetch('/api/configuration',{signal:controller.signal}).then(r=>r.ok?r.json():{}).then((c:{model_notice?:string})=>setNotice(c.model_notice??'')).catch(()=>{});
    return ()=>controller.abort();},[]);
  const services=useMemo(()=>createServices(setInspection),[]);
  const close=()=>{services.closeEvidence();setInspection(undefined);};
  return <EvidenceContext.Provider value={{inspection,close}}><WorkspaceProvider value={services}>{children}<ModelNotice text={notice}/></WorkspaceProvider></EvidenceContext.Provider>;
}
