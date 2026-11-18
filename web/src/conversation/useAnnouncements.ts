'use client';
import {useCallback,useEffect,useRef,useState} from 'react';

/** One queue for progress and action feedback. Completion clears pending progress. */
export function useAnnouncements(){
 const [message,setMessage]=useState('');
 const last=useRef<number|null>(null),pending=useRef(''),timer=useRef<ReturnType<typeof setTimeout>|undefined>(undefined);
 const say=useCallback((text:string)=>{
  if(!text)return;
  pending.current=text;
  if(timer.current!==undefined)return;
  const wait=last.current===null?0:Math.max(0,2000-(Date.now()-last.current));
  const deliver=()=>{timer.current=undefined;last.current=Date.now();setMessage(pending.current);pending.current='';};
  if(!wait)deliver();else timer.current=setTimeout(deliver,wait);
 },[]);
 const finish=useCallback((text:string)=>{
  clearTimeout(timer.current);timer.current=undefined;pending.current='';last.current=Date.now();setMessage(text);
 },[]);
 useEffect(()=>()=>clearTimeout(timer.current),[]);
 return {message,say,finish};
}
