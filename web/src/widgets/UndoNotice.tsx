'use client';
import React from 'react';
import type {WidgetInteractionInteraction} from '../generated/contracts';
export function UndoNotice({undo,disabled,onUndo}:{undo?:WidgetInteractionInteraction['undo'];disabled?:boolean;onUndo:(scope:'turn'|'call')=>Promise<void>}){
 return <span><button type="button" disabled={disabled||!undo?.turn.eligible} onClick={()=>void onUndo('turn')}>Undo turn</button>
  <button type="button" disabled={disabled||!undo?.call.eligible} onClick={()=>void onUndo('call')}>Undo last call</button>
  {undo?.turn.code==='DEPENDENT_ITEMS'&&<span role="status">Turn undo is blocked by {undo.turn.dependencies.map(d=>`v${d.version}: ${d.summary}`).join('; ')}. Keep current{undo.call.eligible?' or undo the last call':''}.</span>}
 </span>;
}
