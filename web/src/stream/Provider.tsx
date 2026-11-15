'use client';
import React, { useMemo, useState } from 'react';
import { WorkspaceProvider } from '../board/WorkspaceProvider';
import { createServices } from './services';
import { Inspector } from './Inspector';
import type { Inspection } from './types';
export function StreamProvider({children}:{children:React.ReactNode}){
  const [inspection,setInspection]=useState<Inspection>();
  const services=useMemo(()=>createServices(setInspection),[]);
  return <WorkspaceProvider value={services}>{children}{inspection&&<Inspector data={inspection} onClose={()=>setInspection(undefined)}/>}</WorkspaceProvider>;
}
