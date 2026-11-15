import { createParser } from 'eventsource-parser';
import type { ClientStreamPart } from '../generated/contracts';

export async function readStream(response:Response, after:number,
  apply:(part:ClientStreamPart,seq:number)=>Promise<void>, advance?:(seq:number)=>void):Promise<number> {
  if (!response.ok || !response.body) throw new Error('Stream unavailable');
  let cursor=after;
  const queue:{id?:string;data:string}[]=[];
  const parser=createParser({onEvent:event=>queue.push(event)});
  const decoder=new TextDecoder();const reader=response.body.getReader();
  try {
    while(true){
      const {value,done}=await reader.read();parser.feed(decoder.decode(value,{stream:!done}));
      for(const event of queue.splice(0)){
        if(event.data==='[DONE]')continue;
        const part=JSON.parse(event.data);
        if(!part.type?.startsWith('data-'))continue;
        const seq=Number(event.id);
        if(!Number.isSafeInteger(seq)||seq<1)throw new Error('Invalid sequence');
        if(seq<=cursor)continue;
        if(seq!==cursor+1)throw new Error('Missing sequence');
        await apply(part,seq);cursor=seq;advance?.(cursor);
      }
      if(done)return cursor;
    }
  }finally{reader.releaseLock();}
}
