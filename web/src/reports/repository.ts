import type { LayoutRepository, ReportLayout, ReportLayoutPut } from '../board/types';
export class ReportError extends Error { constructor(public status:number){super(`Request failed (${status})`);} }
export async function request<T>(url:string,method='GET',payload?:unknown):Promise<T>{
 const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),5000);
 try{
  const response=await fetch(url,{method,signal:controller.signal,headers:payload===undefined?{}:{'content-type':'application/json'},body:payload===undefined?undefined:JSON.stringify(payload)});
  if(!response.ok)throw new ReportError(response.status);
  return await response.json();
 }finally{clearTimeout(timer);}
}
export function layoutRepository():LayoutRepository{
 return {load:report=>request<ReportLayout>(`/api/reports/${report}`),save:(report,body:ReportLayoutPut)=>request<ReportLayout>(`/api/reports/${report}/layout`,'PUT',body)};
}
