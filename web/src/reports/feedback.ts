import type { FeedbackEvent, ReportWorkspaceFeedbackPost } from '../generated/contracts';
export type FeedbackRequest = ReportWorkspaceFeedbackPost;
export const newer = (a:FeedbackEvent|undefined,b:FeedbackEvent) => !a || `${b.created_at}:${b.feedback_id}` >= `${a.created_at}:${a.feedback_id}` ? b : a;
export class FeedbackQueue {
 private tail:Promise<unknown>=Promise.resolve();
 constructor(private submit:(request:FeedbackRequest)=>Promise<FeedbackEvent>){}
 send(request:FeedbackRequest):Promise<FeedbackEvent>{
  const body=structuredClone(request);
  const result=this.tail.then(async()=>{
   let delay=1000;
   for(;;){try{return await this.submit(body);}catch(error){
    const status=(error as {status?:number}).status;
    if(status && status!==503 && status!==504)throw error;
    await new Promise(r=>setTimeout(r,delay));delay=Math.min(30000,delay*2);
   }}
  });
  this.tail=result.catch(()=>{});return result;
 }
}
