'use client';
import React, { useMemo, useState } from 'react';
import { WorkspaceProvider } from '../board/WorkspaceProvider';
import { createServices } from './services';
import { Inspector } from './Inspector';
import type { Inspection } from './types';
export function StreamProvider({children}:{children:React.ReactNode}){
  const [inspection,setInspection]=useState<Inspection>();
  const services=useMemo(()=>createServices(setInspection),[]);
  return <WorkspaceProvider value={services}><style>{`
      .source-list { margin: 12px 0; color: var(--ink-2); }
      .source-list summary { cursor: pointer; }
      .stream-inspector dd { margin: 0 0 10px; }
      .stream-inspector dt { color: var(--ink-2); font-size: 12px; }
      @media(max-width: 700px) {
        .workspace-shell { min-width: 0; height: auto; display: flex; flex-direction: column; }
        .navigation-rail { flex-direction: row; height: 50px; padding: 8px 16px; }
        .workspace-main { width: 100%; }
        .report-header { flex-direction: column; align-items: flex-start; gap: 8px; padding: 16px; }
        .report-header h1 { font-size: 18px; }
        .board-region { overflow: visible; padding-bottom: 12px; }
        .board-static { grid-template-columns: minmax(0, 1fr); }
        .board-static > div { height: 580px; }
        .conversation-dock { width: 100%; height: auto; border-top: 1px solid var(--hairline); }
        .conversation-history { overflow: visible; }
        .tile-title { white-space: normal; }
        .start-page { padding: 20px; }
        .example-questions { grid-template-columns: 1fr; }
      }
    `}</style>{children}{inspection&&<Inspector data={inspection} onClose={()=>setInspection(undefined)}/>}</WorkspaceProvider>;
}
