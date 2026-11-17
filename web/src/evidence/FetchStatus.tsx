'use client';
import React, {useEffect, useRef, useState} from 'react';
import type {FetchChipAction, FetchStatus} from '../generated/contracts';

export type FetchControlProps = {
  offerId:string; label:string; disabled?:boolean;
  read:(offerId:string,signal:AbortSignal)=>Promise<FetchStatus|null>;
  request:(offerId:string,signal:AbortSignal)=>Promise<FetchStatus>;
  onAskAgain?:(action:FetchChipAction)=>Promise<void>;
};

export function FetchControl(props:FetchControlProps){
  const {offerId,label,disabled}=props;
  const callbacks=useRef(props);callbacks.current=props;
  const [status,setStatus]=useState<FetchStatus|null>();
  const [warning,setWarning]=useState(false);
  const [busy,setBusy]=useState(false);
  const [cycle,setCycle]=useState(0);
  const [chipError,setChipError]=useState('');
  const locked=useRef(false), intent=useRef(false), previousOffer=useRef(offerId);
  const chipLocked=useRef(false);
  useEffect(()=>{
    const controller=new AbortController();let timer:ReturnType<typeof setTimeout>|undefined;
    let errors=0;
    if(previousOffer.current!==offerId){
      previousOffer.current=offerId;intent.current=false;locked.current=false;
      setStatus(undefined);setWarning(false);setChipError('');
    }
    const submit=intent.current;intent.current=false;
    async function poll(post=false){
      try{
        const value=post?await callbacks.current.request(offerId,controller.signal):await callbacks.current.read(offerId,controller.signal);
        if(controller.signal.aborted)return;
        setStatus(value);setWarning(false);errors=0;
        if(value&&!value.terminal)timer=setTimeout(()=>void poll(),Math.max(1000,Math.min(10000,value.retry_after_ms??2000)));
      }catch{
        if(controller.signal.aborted)return;
        // A transport failure is not a failed acquisition. Recover a lost POST
        // by reading the server receipt; never submit automatically a second time.
        setWarning(true);errors++;
        if(errors<5)timer=setTimeout(()=>void poll(),Math.min(10000,2000*errors));
      }finally{
        if(!controller.signal.aborted){locked.current=false;setBusy(false);}
      }
    }
    void poll(submit);
    return ()=>{controller.abort();clearTimeout(timer);};
  },[offerId,cycle]);
  function start(){
    if(locked.current||disabled||status!==null)return;
    locked.current=true;intent.current=true;setBusy(true);setCycle(n=>n+1);
  }
  async function askAgain(){
    if(chipLocked.current||!status?.ask_again||!callbacks.current.onAskAgain)return;
    chipLocked.current=true;setBusy(true);setChipError('');
    try{await callbacks.current.onAskAgain(status.ask_again.action);}
    catch(error){setChipError(error instanceof Error?error.message:'This answer could not be resumed.');}
    finally{chipLocked.current=false;setBusy(false);}
  }
  return <div className="fetch-control" data-offer-id={offerId}>
    <button type="button" className="chip" disabled={disabled||busy||status!==null||warning} onClick={start}>{label}</button>
    {status&&<div role={status.state==='failed'?'alert':'status'} aria-live="polite" className="fetch-progress" data-state={status.state}>
      <strong>{({queued:'Queued',fetching:'Fetching',stored:'Stored',parsed:'Parsed',failed:'Fetch failed'})[status.state]}</strong>
      <span>{status.message}</span>
    </div>}
    {warning&&<div role="status" className="fetch-connection">Cannot reach fetch status. The saved job may still be running.
      <button type="button" className="chip" onClick={()=>setCycle(n=>n+1)}>Check status</button></div>}
    {status?.ask_again&&<button type="button" className="chip" disabled={disabled||busy||!props.onAskAgain} onClick={()=>void askAgain()}
      title={status.ask_again.consequence}>{status.ask_again.label}</button>}
    {chipError&&<p role="alert">{chipError}</p>}
  </div>;
}
