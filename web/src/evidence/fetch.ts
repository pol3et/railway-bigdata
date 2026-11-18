import type {FetchOfferStatus,FetchRequest,FetchResponse,FetchStatus} from '../generated/contracts';

const errors:Record<string,string>={UNAVAILABLE:'This source offer is unavailable.',
  REQUEST_CONFLICT:'This request belongs to another source offer.',ORIGIN_DENIED:'This request could not be authorized.',
  FETCH_UNAVAILABLE:'The fetch service is temporarily unavailable.'};

async function fetchJSON<T>(url:string,signal:AbortSignal,body?:FetchRequest):Promise<T>{
  const controller=new AbortController();
  const abort=()=>controller.abort();signal.addEventListener('abort',abort,{once:true});
  if(signal.aborted)controller.abort();
  const timeout=setTimeout(abort,10000);
  try{
    const response=await fetch(url,{method:body?'POST':'GET',signal:controller.signal,cache:'no-store',
      headers:body?{'content-type':'application/json'}:undefined,body:body?JSON.stringify(body):undefined});
    const value=await response.json();
    if(!response.ok&&!(response.status===422&&value.status?.state==='failed'))throw new Error(errors[value.code]??'The fetch service is temporarily unavailable.');
    return value;
  }finally{clearTimeout(timeout);signal.removeEventListener('abort',abort);}
}

export async function requestFetch(payload:FetchRequest,signal:AbortSignal):Promise<FetchStatus>{
  const result=await fetchJSON<FetchResponse>('/api/fetch',signal,payload);
  if(result.status?.offer_id!==payload.offer_id)throw new Error('The source offer changed. Check status again.');
  return result.status;
}

export async function readFetch(conversationId:string,offerId:string,signal:AbortSignal):Promise<FetchStatus|null>{
  const result=await fetchJSON<FetchOfferStatus>(`/api/fetch/offers/${encodeURIComponent(offerId)}?conversation_id=${encodeURIComponent(conversationId)}`,signal);
  if(result.status&&result.status.offer_id!==offerId)throw new Error('The source offer changed. Check status again.');
  return result.status;
}
