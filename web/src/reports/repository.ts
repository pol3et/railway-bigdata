import type { LayoutRepository, ReportLayout, ReportLayoutPut } from '../board/types';
import type { ReportList, ReportListRename, ReportListMutation, ReportListRenamed, ReportListLifecycle,
 ReportHistory, ReportHistoryRestore, ReportHistoryRemove, ReportHistorySnapshot } from '../generated/contracts';
export class ReportError extends Error {
 public code?:string; public expectedHead?:number; public actualHead?:number;
 constructor(public status:number, detail?:{code?:string,expected_head?:number,actual_head?:number}){
  super(`Request failed (${status})`);this.code=detail?.code;this.expectedHead=detail?.expected_head;this.actualHead=detail?.actual_head;
 }
}
export async function request<T>(url:string,method='GET',payload?:unknown):Promise<T>{
 const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),5000);
 try{
  const response=await fetch(url,{method,signal:controller.signal,headers:payload===undefined?{}:{'content-type':'application/json'},body:payload===undefined?undefined:JSON.stringify(payload)});
  if(!response.ok){let detail;try{detail=await response.json();}catch{}throw new ReportError(response.status,detail);}
  return await response.json();
 }finally{clearTimeout(timer);}
}
export function layoutRepository():LayoutRepository{
 return {load:report=>request<ReportLayout>(`/api/reports/${report}`),save:(report,body:ReportLayoutPut)=>request<ReportLayout>(`/api/reports/${report}/layout`,'PUT',body)};
}

/** Bodies keep the caller's request id so a network retry replays one receipt. */
export function reportRepository(){
 const path=(id:string)=>`/api/reports/${encodeURIComponent(id)}`;
 return {
  list:(options:{status?:'active'|'trashed';limit?:number;cursor?:string|null}={})=>{
   const query=new URLSearchParams({status:options.status??'active',limit:String(options.limit??50)});
   if(options.cursor)query.set('cursor',options.cursor);
   return request<ReportList>(`/api/reports?${query}`);
  },
  rename:(id:string,body:ReportListRename)=>request<ReportListRenamed>(path(id),'PATCH',body),
  trash:(id:string,body:ReportListMutation)=>request<ReportListLifecycle>(`${path(id)}/trash`,'POST',body),
  restoreFromTrash:(id:string,body:ReportListMutation)=>request<ReportListLifecycle>(`${path(id)}/restore-from-trash`,'POST',body),
  versions:(id:string,limit=100)=>request<ReportHistory>(`${path(id)}/versions?limit=${limit}`),
  preview:(id:string,version:number)=>request<ReportHistorySnapshot>(`${path(id)}/versions/${version}`),
  restore:(id:string,body:ReportHistoryRestore)=>request<ReportHistorySnapshot>(`${path(id)}/restore`,'POST',body),
  removeWidget:(id:string,widgetId:string,body:ReportHistoryRemove)=>request<ReportHistorySnapshot>(`${path(id)}/items/${encodeURIComponent(widgetId)}/remove`,'POST',body)
 };
}
