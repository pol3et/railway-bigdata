'use client';
import React from 'react';
import type {WidgetInteractionInteraction} from '../generated/contracts';
// Two undo scopes in plain words: the last change, or everything the last answer did to this widget.
// A scope that cannot be undone is marked so the stylesheet can hide it instead of showing a dead button.
export function UndoNotice({undo,disabled,onUndo}:{undo?:WidgetInteractionInteraction['undo'];disabled?:boolean;onUndo:(scope:'turn'|'call')=>Promise<void>}){
 const call=!!undo?.call.eligible,turn=!!undo?.turn.eligible;
 return <span className="vw-undo">
  <button type="button" aria-label="Undo last change" title="Undo the last change to this widget" data-eligible={String(call)}
   disabled={disabled||!call} onClick={()=>void onUndo('call')}>Undo</button>
  <button type="button" title="Undo every change the last answer made to this widget" data-eligible={String(turn)}
   disabled={disabled||!turn} onClick={()=>void onUndo('turn')}>Undo answer</button>
  {undo?.turn.code==='DEPENDENT_ITEMS'&&<span role="status" className="vw-undo-note">The whole answer cannot be undone while later edits depend on it ({undo.turn.dependencies.map(d=>`version ${d.version}: ${d.summary}`).join('; ')}).{call?' You can still undo the last change.':''}</span>}
 </span>;
}
