'use client';
import React from 'react';
import type {WidgetInteractionInteraction} from '../generated/contracts';
// Board tiles always supply report history. Standalone widget controls retain
// their interaction contract; they are never a fallback when report history fails.
export function UndoNotice({undo,disabled,onUndo,history}:{undo?:WidgetInteractionInteraction['undo'];disabled?:boolean;onUndo?:(scope:'turn'|'call')=>Promise<void>;
 history?:{canUndo:boolean;onBack:()=>Promise<void>}}){
 if(history)return <span className="vw-undo"><button type="button" data-tile-action data-eligible="true" aria-label="Undo last report change"
  title="Back: undo the last change to this report" disabled={!history.canUndo} onClick={()=>void history.onBack()}>Undo last report change</button></span>;
 const call=!!undo?.call.eligible,turn=!!undo?.turn.eligible;
 return <span className="vw-undo">
  <button type="button" aria-label="Undo last change" title="Undo the last change to this widget" data-eligible={String(call)}
   disabled={disabled||!call||!onUndo} onClick={()=>void onUndo?.('call')}>Undo</button>
  <button type="button" title="Undo every change the last answer made to this widget" data-eligible={String(turn)}
   disabled={disabled||!turn||!onUndo} onClick={()=>void onUndo?.('turn')}>Undo answer</button>
  {undo?.turn.code==='DEPENDENT_ITEMS'&&<span role="status" className="vw-undo-note">The whole answer cannot be undone while later edits depend on it ({undo.turn.dependencies.map(d=>`version ${d.version}: ${d.summary}`).join('; ')}).{call?' You can still undo the last change.':''}</span>}
 </span>;
}
