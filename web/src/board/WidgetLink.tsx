'use client';
import React, {createContext, useContext} from 'react';
import {useStore} from 'zustand';
import type {BoardStore} from './store';

export const BoardHistoryContext=createContext<BoardStore|null>(null);
/** Chat lane seam: use this state in Answer's widget chip, or render WidgetLink. */
export function useWidgetLink(widgetId:string, supplied?:BoardStore) {
  const context=useContext(BoardHistoryContext),store=supplied??context;
  if(!store)throw new Error('Widget links need BoardHistoryContext or a store');
  const state=useStore(store);
  const removed=!state.layout.some(item=>item.item_id===widgetId);
  const disabled=state.historyBusy||state.historyLoading||state.historyPreview!==null||Object.values(state.activeRuns).some(Boolean)||removed&&!state.history;
  return {removed,disabled,restore:()=>state.restoreWidget(widgetId),locate:()=>{
    const target=document.getElementById(`widget-${widgetId}`);
    target?.scrollIntoView({block:'nearest',behavior:window.matchMedia?.('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
    target?.querySelector<HTMLElement>('.tile-header')?.focus({preventScroll:true});
  }};
}
export function WidgetLink({widgetId,title='Result on the board',store}:{widgetId:string;title?:string;store?:BoardStore}) {
  const link=useWidgetLink(widgetId,store);
  return <button type="button" className="chip" disabled={link.disabled} onClick={()=>link.removed?void link.restore():link.locate()}>
    {link.removed?'Removed from the board · Restore':title}
  </button>;
}
