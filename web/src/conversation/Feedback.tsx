'use client';
import React, {useEffect,useRef,useState} from 'react';
import type {BoardStore} from '../board/store';
import type {FeedbackEvent} from '../generated/contracts';
import {FeedbackQueue,newer,type FeedbackRequest} from '../reports/feedback';
export type FeedbackActions={onFeedback?:(request:FeedbackRequest)=>Promise<FeedbackEvent>;feedbackFor?:(run:string)=>FeedbackEvent|undefined};
const reasons=['wrong_number','wrong_source','missing_data','unclear','slow','other'] as const;
const reasonLabels:Record<(typeof reasons)[number],string>={wrong_number:'Wrong number',wrong_source:'Wrong source',missing_data:'Missing data',unclear:'Unclear',slow:'Too slow',other:'Other'};
export function Feedback({store,run,initial,send}:{store:BoardStore;run:string;initial?:FeedbackEvent;send:(request:FeedbackRequest)=>Promise<FeedbackEvent>}){
 const [latest,setLatest]=useState(initial);const [choice,setChoice]=useState<FeedbackEvent['polarity']>(initial?.polarity??'cleared');
 const [tags,setTags]=useState<FeedbackEvent['reason_tags']>(initial?.reason_tags??[]);const [text,setText]=useState(initial?.text??'');
 const [error,setError]=useState(false);const [busy,setBusy]=useState(0);const alive=useRef(true);
 const selected=useRef<FeedbackRequest|undefined>(undefined);const queue=useRef<FeedbackQueue|undefined>(undefined);if(!queue.current)queue.current=new FeedbackQueue(send);
 useEffect(()=>()=>{alive.current=false;},[]);
 function submit(req:FeedbackRequest){selected.current=req;setChoice(req.polarity);setBusy(n=>n+1);setError(false);
  void queue.current!.send(req).then(reply=>{if(alive.current)setLatest(old=>newer(old,reply));}).catch(()=>{if(alive.current)setError(true);}).finally(()=>{if(alive.current)setBusy(n=>n-1);});
 }
 function click(polarity:'like'|'dislike'){
  const withdrawal=choice===polarity;
  const pins=withdrawal?(selected.current?.widget_versions_shown??latest?.widget_versions_shown??[]):Object.entries(store.getState().displayed).map(([widget_id,version])=>({widget_id,version}));
  setTags([]);setText('');submit({client_request_id:crypto.randomUUID(),report_id:store.getState().reportId,run_id:run,polarity:withdrawal?'cleared':polarity,reason_tags:[],text:null,widget_versions_shown:pins});
 }
 function explain(){const base=selected.current??(latest&&{client_request_id:'',report_id:store.getState().reportId,run_id:run,polarity:latest.polarity,reason_tags:latest.reason_tags,text:latest.text,widget_versions_shown:latest.widget_versions_shown});if(base)submit({...base,client_request_id:crypto.randomUUID(),reason_tags:tags,text:text||null});}
 return <div className="feedback-controls" aria-label="Answer feedback">
  <span className="btn-group" role="group" aria-label="Rate this answer"><button aria-pressed={choice==="like"} onClick={()=>click("like")}>Like</button><button aria-pressed={choice==="dislike"} onClick={()=>click("dislike")}>Dislike</button></span>
  {choice!=='cleared'&&<details><summary>Explain (optional)</summary><div className="feedback-reasons">{reasons.map(tag=><label key={tag}><input type="checkbox" checked={tags.includes(tag)} onChange={()=>setTags(old=>old.includes(tag)?old.filter(x=>x!==tag):[...old,tag])}/>{reasonLabels[tag]}</label>)}
  <textarea aria-label="Feedback explanation" value={text} onChange={e=>setText(Array.from(e.target.value).slice(0,2000).join(''))}/><button onClick={explain}>Save explanation</button></div></details>}
  {busy>0&&<span role="status">Saving feedback…</span>}{error&&<span role="alert">Feedback could not be saved.</span>}
 </div>;
}
