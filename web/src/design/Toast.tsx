'use client';
import React, { useEffect } from 'react';

export function Toast({message,action,onAction,onDismiss,disabled,duration=8000}:{
  message:string;action:string;onAction:()=>void;onDismiss:()=>void;disabled?:boolean;duration?:number;
}) {
  useEffect(()=>{const timer=setTimeout(onDismiss,duration);return()=>clearTimeout(timer);},[onDismiss,duration]);
  return <div className="history-toast" role="status"><span>{message} </span>
    <button type="button" disabled={disabled} onClick={onAction}>{action}</button>
  </div>;
}
