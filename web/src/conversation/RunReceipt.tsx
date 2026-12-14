'use client';
import React from 'react';

export type ModelCallReceipt={model_id:string;profile:string;settled_micro_usd:number|null;reserved_micro_usd:number};
export type GuardReceipt={name:string;outcome:'applied'|'blocked'};
export type ApprovalReceipt={status:'pending'|'accepted'|'rejected'|'expired';applied:boolean;version:number|null};
export type RunDetails={calls:ModelCallReceipt[];guards:GuardReceipt[];approval:ApprovalReceipt|null};
export function approvalMessage(receipt?:ApprovalReceipt|null){
 if(!receipt||receipt.status==='pending')return '';
 if(receipt.status==='accepted')return receipt.applied?`Change applied — version ${receipt.version}`:'Change accepted — application has not completed';
 return `Change ${receipt.status} — the saved chart is unchanged`;
}
export function useRunDetails(run:string,ready:boolean,revision:number,read?:((run:string)=>Promise<RunDetails>)){
 const [value,setValue]=React.useState<RunDetails>();
 React.useEffect(()=>{
  if(!ready||!read)return;
  let disposed=false;
  void read(run).then(data=>{if(!disposed&&Array.isArray(data.calls)&&Array.isArray(data.guards))setValue(data);}).catch(()=>{});
  return ()=>{disposed=true;};
 },[run,ready,revision,read]);
 return value;
}
export function RunReceipt({calls}:{calls:ModelCallReceipt[]}){
 if(!calls.length)return null;
 const scripted=calls.every(c=>c.profile==='scripted'||c.model_id==='scripted-test');
 const model=[...new Set(calls.map(c=>c.model_id))].join(', ');
 const cost=calls.reduce((sum,c)=>sum+(c.settled_micro_usd??c.reserved_micro_usd),0);
 const reserved=calls.some(c=>c.settled_micro_usd===null||c.reserved_micro_usd>0);
 return <small className="answer-receipt" aria-label="Answer model and cost">{scripted?'Scripted model · no real model call':`${model} · $${(cost/1_000_000).toFixed(6)} ${reserved?'reserved':'settled'}`}</small>;
}
