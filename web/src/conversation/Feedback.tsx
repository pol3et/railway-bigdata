'use client';
import React, {useEffect,useRef,useState} from 'react';
import type {BoardStore} from '../board/store';
import type {FeedbackEvent} from '../generated/contracts';
import {FeedbackQueue,newer,type FeedbackRequest} from '../reports/feedback';
import {Icon} from '../design/Icon';
export type FeedbackActions={onFeedback?:(request:FeedbackRequest)=>Promise<FeedbackEvent>;feedbackFor?:(run:string)=>FeedbackEvent|undefined};
const reasons=['wrong_number','wrong_source','missing_data','unclear','slow','other'] as const;
const reasonLabels:Record<(typeof reasons)[number],string>={wrong_number:'Wrong number',wrong_source:'Wrong source',missing_data:'Missing data',unclear:'Unclear',slow:'Too slow',other:'Other'};
export function Feedback({store,run,initial,send,onAnnounce}:{store:BoardStore;run:string;initial?:FeedbackEvent;send:(request:FeedbackRequest)=>Promise<FeedbackEvent>;onAnnounce?:(text:string)=>void}){
 const [latest,setLatest]=useState(initial);const [choice,setChoice]=useState<FeedbackEvent['polarity']>(initial?.polarity??'cleared');
 const [tags,setTags]=useState<FeedbackEvent['reason_tags']>(initial?.reason_tags??[]);const [text,setText]=useState(initial?.text??'');
 const [error,setError]=useState(false);const [busy,setBusy]=useState(0);const alive=useRef(true);
 const [open,setOpen]=useState(false);const trigger=useRef<HTMLButtonElement>(null);const panel=useRef<HTMLDivElement>(null);
 const selected=useRef<FeedbackRequest|undefined>(undefined);const queue=useRef<FeedbackQueue|undefined>(undefined);if(!queue.current)queue.current=new FeedbackQueue(send);
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;};},[]);
 useEffect(()=>{if(!open)return;panel.current?.querySelector<HTMLButtonElement>('button')?.focus();const key=(event:KeyboardEvent)=>{if(event.key==='Escape'){setOpen(false);trigger.current?.focus();}};document.addEventListener('keydown',key);return()=>document.removeEventListener('keydown',key);},[open]);
 function submit(req:FeedbackRequest){selected.current=req;setChoice(req.polarity);setBusy(n=>n+1);setError(false);
  onAnnounce?.('Saving feedback…');
  void queue.current!.send(req).then(reply=>{if(alive.current){setLatest(old=>newer(old,reply));onAnnounce?.('Feedback saved');}}).catch(()=>{if(alive.current){setError(true);onAnnounce?.('Feedback could not be saved.');}}).finally(()=>{if(alive.current)setBusy(n=>n-1);});
 }
 function click(polarity:'like'|'dislike'){
  const withdrawal=choice===polarity;
  setOpen(polarity==='dislike'&&!withdrawal);
  const pins=withdrawal?(selected.current?.widget_versions_shown??latest?.widget_versions_shown??[]):Object.entries(store.getState().displayed).map(([widget_id,version])=>({widget_id,version}));
  setTags([]);setText('');submit({client_request_id:crypto.randomUUID(),report_id:store.getState().reportId,run_id:run,polarity:withdrawal?'cleared':polarity,reason_tags:[],text:null,widget_versions_shown:pins});
 }
 function explain(){const base=selected.current??(latest&&{client_request_id:'',report_id:store.getState().reportId,run_id:run,polarity:latest.polarity,reason_tags:latest.reason_tags,text:latest.text,widget_versions_shown:latest.widget_versions_shown});if(base)submit({...base,client_request_id:crypto.randomUUID(),reason_tags:tags,text:text||null});}
 return <div className="feedback-controls" aria-label="Answer feedback">
  <span role="group" aria-label="Rate this answer"><button className="icon-button" aria-label="Like" title="Like" aria-pressed={choice==="like"} onClick={()=>click("like")}><Icon name="thumb-up" filled={choice==='like'}/><span className="sr-only">Like</span></button><button ref={trigger} className="icon-button" aria-label="Dislike" title="Dislike" aria-pressed={choice==="dislike"} aria-haspopup="dialog" aria-expanded={open} onClick={()=>click("dislike")}><Icon name="thumb-down" filled={choice==='dislike'}/><span className="sr-only">Dislike</span></button></span>
  {open&&<div ref={panel} className="feedback-popover" role="dialog" aria-label="Why?"><div className="feedback-popover-heading"><strong>Why?</strong><button className="icon-button" aria-label="Close feedback reasons" onClick={()=>{setOpen(false);trigger.current?.focus();}}><Icon name="close"/></button></div><div className="feedback-reasons">{reasons.map(tag=><button className="chip reason-chip" key={tag} aria-pressed={tags.includes(tag)} onClick={()=>setTags(old=>old.includes(tag)?old.filter(x=>x!==tag):[...old,tag])}>{reasonLabels[tag]}</button>)}
  <textarea aria-label="Feedback explanation" placeholder="Anything else? (optional)" value={text} onChange={e=>setText(Array.from(e.target.value).slice(0,2000).join(''))}/><button aria-label="Send" onClick={()=>{explain();setOpen(false);trigger.current?.focus();}}>Send</button></div></div>}
  {busy>0&&<span role={onAnnounce?undefined:'status'}>Saving feedback…</span>}{error&&<span role={onAnnounce?undefined:'alert'}>Feedback could not be saved.</span>}
 </div>;
}
