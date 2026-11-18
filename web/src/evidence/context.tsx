'use client';
import React,{createContext,useContext,useEffect,useRef} from 'react';
import type {Inspection} from '../stream/types';
import {EvidencePanel} from './EvidencePanel';

export const EvidenceContext=createContext<{inspection?:Inspection;close:()=>void}>({close(){}});
export const useEvidencePanel=()=>useContext(EvidenceContext);
export function EvidenceSlot({children}:{children:React.ReactNode}) {
 const {inspection,close}=useEvidencePanel();
 const closeRef=useRef(close);closeRef.current=close;
 const mounted=useRef(false);
 useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false;queueMicrotask(()=>{if(!mounted.current)closeRef.current();});};},[]);
 return <><div className="evidence-conversation" hidden={!!inspection}>{children}</div>
  {inspection&&<EvidencePanel data={inspection} onClose={close}/>}</>;
}
