import type {BoardStore} from '../board/store';
import {clientWidget,readInteraction,mutateWidget} from '../widgets/actions';
import type { WorkspaceServices } from '../board/WorkspaceProvider';
import type { ShellPart, UserMessage, WidgetPart } from '../board/types';
import type { Selection, SelectionMarkKey } from '../generated/contracts';
import { request } from '../reports/repository';
import type { FeedbackEvent } from '../generated/contracts';
import { newer } from '../reports/feedback';
import { layoutRepository } from '../reports/repository';
import { createRendererHost, type HostOptions } from '../widgets/host';
import {boundMark} from './bound-values';
import {markFor} from '../widgets/selection';
import {presetLabel} from '../widgets/format';
import { readStream } from './transport';
import type { Display, Inspection, Segment, Snapshot } from './types';
import {clientAction, wireAction, type ChipAction, type WireChipAction} from './agentic';
import {readFetch,requestFetch} from '../evidence/fetch';

async function json(url:string, payload?:unknown, signal?:AbortSignal){
  const response=await fetch(url,payload===undefined?{signal}:{signal,method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(payload)});
  if(!response.ok)throw new Error(`Request failed (${response.status})`);
  return response.json();
}
export function createServices(inspect:(data:Inspection)=>void):WorkspaceServices & {closeEvidence:()=>void}{
  let board:BoardStore|undefined;
  const attempts=new Map<string,{id:string;hash:string}>();
  const reports=new Map<string,Snapshot>();
  const starts=new Map<string,{requestId:string;boot?:{report_id:string;conversation_id:string}}>();
  const pending=new Map<string,{client_request_id:string;message:{id:string;text:string}}>();
  const chipAttempts=new Map<string,string>();
  const fetchAttempts=new Map<string,string>();
  const admissionLocks=new Set<string>();
  const inputs=new Map<string,{action:WireChipAction|null;text:string;answerTo:string|null}>();
  const displays=new Map<string,Display>();const widgets=new Map<string,{widget:WidgetPart;run?:string}>();
  const answerWidgets=new Map<string,{widgetId:string;version:number}[]>();
  const sourceRuns=new Map<string,string>();
  const sinks=new Map<string,{part:(p:ShellPart,r:string)=>void;user:(u:UserMessage)=>void;start:(run:string)=>void}>();
  const selections=new Map<string,Selection>();
  const webRequests=new Map<string,string>();
  async function webRequest(url:string,payload?:Record<string,unknown>){
    const response=await fetch(url,payload?{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(payload)}:{});
    const data=await response.json();if(!response.ok)throw new Error(data.error?.message??'Web search unavailable.');return data;
  }
  function webIdentity(reportId:string,key:string){
    const report=reports.get(reportId);if(!report)throw new Error('Report unavailable');
    if(!webRequests.has(key))webRequests.set(key,crypto.randomUUID());
    return {conversation_id:report.conversation_id,report_id:reportId,client_request_id:webRequests.get(key)!};
  }
  let inspectionRequest=0;let inspectionAbort:AbortController|undefined;
  function evidenceMarks(ids:string[],run:string):SelectionMarkKey[]{
    return [...widgets.values()].filter(hit=>hit.run===run&&board?.getState().displayed[hit.widget.widgetId]===hit.widget.version).flatMap(({widget})=>
      widget.renderTables.main.flatMap(row=>{
        const fields:(string|null)[]=Object.entries(row.values).filter(([key,index])=>key.startsWith('_vw_cell_')&&typeof index==='number'&&widget.cells[index]?.citations.some(c=>ids.includes(c.evidence_id))).map(([key])=>key.slice('_vw_cell_'.length));
        if(!fields.length&&row.evidence_ids.some(id=>ids.includes(id)))fields.push(typeof row.values._vw_column==='string'?row.values._vw_column:null);
        try{return fields.flatMap(field=>widget.spec?.view.ir.layers.filter(layer=>['point','bar','line','text','cell','quote'].includes(layer.mark)).map(layer=>markFor(row,layer.id,field))??[]);}catch{return [];}
      }));
  }
  function showMarks(marks:SelectionMarkKey[]){
    renderer.setHighlight(marks);
    const widgetId=marks[0]?.widget_id;
    if(widgetId&&typeof document!=='undefined')document.getElementById(`widget-${widgetId}`)?.scrollIntoView?.({block:'nearest',inline:'nearest',behavior:'instant'});
  }
  function closeEvidence(){++inspectionRequest;inspectionAbort?.abort();showMarks([]);}
  async function open(ids:string[],run:string|undefined,calculation?:unknown,marks=run?evidenceMarks(ids,run):[],opener=typeof document==='undefined'?null:document.activeElement as HTMLElement){
    const request=++inspectionRequest;inspectionAbort?.abort();const controller=new AbortController();inspectionAbort=controller;
    showMarks(marks);
    const retry=()=>{void open(ids,run,calculation,marks,opener);};
    inspect({captures:[],loading:true,opener});
    const values=await Promise.allSettled(ids.map(async id=>{
      // Accepted additions exist in the report snapshot without a widget event.
      // Their source events still carry the run that can inspect each citation.
      const sourceRun=run??sourceRuns.get(id);
      if(!sourceRun)throw new Error('Source run unavailable');
      return json(`/api/evidence/${id}?run_id=${sourceRun}`,undefined,controller.signal);
    }));
    if(request!==inspectionRequest||controller.signal.aborted)return;
    inspect({captures:values.flatMap(v=>v.status==='fulfilled'?v.value.captures:[]),calculation,opener,retry,
      guards:values.flatMap(v=>v.status==='fulfilled'?(v.value.guards??[]):[]),
      documents:values.flatMap(v=>v.status==='fulfilled'?(v.value.documents??[]):[]),
      unavailableSources:values.filter(v=>v.status==='rejected').length});
  }
  function remember(part:ShellPart,run:string){
    if(part.type==='data-answer')answerWidgets.set(run,part.data.widgetRefs);
    if(part.type==='data-source')sourceRuns.set(part.data.evidenceId,run);
    if(part.type==='data-widget'&&part.data.version>=(widgets.get(part.data.widgetId)?.widget.version??0))widgets.set(part.data.widgetId,{widget:part.data,run});
  }
  async function admit(reportId:string, payload:unknown){
    if(admissionLocks.has(reportId))throw new Error('An action is already in progress. Please wait.');
    admissionLocks.add(reportId);
    try {
      const response=await fetch('/api/chat',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(payload)});
      if(!response.ok){
        const body=await response.json().catch(()=>null);
        throw new Error(typeof body?.error?.message==='string'?body.error.message:`Request failed (${response.status})`);
      }
      void response.body?.cancel();
      const run=response.headers.get('x-run-id');if(!run)throw new Error('Missing run');
      return run;
    }finally{admissionLocks.delete(reportId);}
  }
  function startRun(reportId:string,run:string){
    const report=reports.get(reportId)!;
    // An admission replay must not reset a cursor or duplicate a conversation turn.
    if(!(run in report.cursors)){
      report.active_run_ids.push(run);report.cursors[run]=0;sinks.get(reportId)?.start(run);
    }
  }
  async function applyPatch(reportId:string,action:ChipAction){
    const report=reports.get(reportId);if(!report)throw new Error('Report unavailable');
    const wire=wireAction(action);
    const key=JSON.stringify([reportId,wire]);
    const requestId=chipAttempts.get(key)??crypto.randomUUID();chipAttempts.set(key,requestId);
    const run=await admit(reportId,{conversation_id:report.conversation_id,report_id:reportId,client_request_id:requestId,
      message:null,selection:[],answer_to:null,action:wire});
    chipAttempts.delete(key);inputs.set(run,{action:wire,text:'',answerTo:null});startRun(reportId,run);
    // Only the server supplies this turn's display text. A failed refresh cannot
    // change an accepted action into a text request or a fabricated user message.
    try {
      const fresh:Snapshot=await json(`/api/reports/${reportId}`);
      for(const message of fresh.user_messages.filter(m=>m.run_id===run)){
        if(!report.user_messages.some(m=>m.id===message.id)){
          report.user_messages.push(message);sinks.get(reportId)?.user({id:message.id,text:message.text,runId:run});
        }
      }
    }catch{/* The admitted run still streams; reopening restores its server message. */}
  }
  async function submit(reportId:string,text:string,selected:Selection[]=[],answerTo:string|null=null){
    const report=reports.get(reportId);if(!report)throw new Error('Report unavailable');
    const key=JSON.stringify([reportId,text,selected,answerTo]);
    const attempt=pending.get(key)??{client_request_id:crypto.randomUUID(),message:{id:crypto.randomUUID(),text}};
    pending.set(key,attempt);const message=attempt.message;
    const run=await admit(reportId,{conversation_id:report.conversation_id,report_id:reportId,client_request_id:attempt.client_request_id,message,selection:selected,answer_to:answerTo});
    pending.delete(key);inputs.set(run,{action:null,text,answerTo});
    const user={...message,run_id:run,action:null,answer_to:answerTo};
    if(!report.user_messages.some(m=>m.run_id===run)){report.user_messages.push(user);sinks.get(reportId)?.user({...message,runId:run});}
    startRun(reportId,run);
  }
  function mark(mark:SelectionMarkKey){
    const hit=widgets.get(mark.widget_id);
    if(!hit||hit.widget.version!==mark.version)return;
    const row=Object.values(hit.widget.renderTables).flat().find(r=>r.row_id===mark.row_id);
    if(!row)return;
    const cells=Object.entries(row.values).filter(([key,index])=>key.startsWith('_vw_cell_')&&typeof index==='number'&&(!mark.column||key==='_vw_cell_'+mark.column));
    const citations=cells.flatMap(([,index])=>hit.widget.cells[Number(index)]?.citations.map(c=>c.evidence_id)??[]);
    const ids=[...new Set(citations.length?citations:row.evidence_ids)];
    if(ids.length)void open(ids,hit.run,undefined,[mark]);
  }
  async function change(action:{widget_id:string;base_version:number;kind?:'view'|'base_period';preset?:any;base_period?:string|null;scope?:'turn'|'call'}){
    if(!board)throw new Error('Report unavailable');const reportId=board.getState().reportId,report=reports.get(reportId)!;
    const key=JSON.stringify([reportId,action]);let attempt=attempts.get(key);
    if(!attempt){
      const current=await readInteraction(action.widget_id,report.conversation_id,reportId);
      if(!current.ok)throw new Error(current.error.message);
      if(current.widget.version!==action.base_version)throw new Error('The widget changed. Reload before editing.');
      attempt={id:crypto.randomUUID(),hash:current.interaction.render_hash};attempts.set(key,attempt);
    }
    const common={conversation_id:report.conversation_id,report_id:reportId,client_request_id:attempt.id,base_version:action.base_version,render_hash:attempt.hash};
    const reply=await mutateWidget(action.widget_id,action.scope?{...common,scope:action.scope}:{...common,kind:action.kind!,preset:action.preset??null,base_period:action.base_period??null},!!action.scope);
    attempts.delete(key);
    if(!reply.ok)throw new Error(reply.error.message+(reply.error.allowed_values.length?' Available: '+reply.error.allowed_values.map(presetLabel).join(', '):''));
    const next=clientWidget(reply.widget);board.getState().applyWidget(next);
    const previous=widgets.get(next.widgetId);if(previous&&next.version>=previous.widget.version)widgets.set(next.widgetId,{...previous,widget:next});
    selections.delete(next.widgetId);
  }
  const rendererOptions:HostOptions={highlight:[],onSelect:selection=>{selections.set(selection.widget_id,selection);board?.getState().select({widgetId:selection.widget_id,version:selection.version});},onOpenMark:mark,
    onEdit:change,onUndo:change,busy:()=>Object.values(board?.getState().activeRuns??{}).some(Boolean),
    interaction:async widget=>{if(!board)throw new Error('Report unavailable');const rid=board.getState().reportId,report=reports.get(rid)!;
      const reply=await readInteraction(widget.widgetId,report.conversation_id,rid);if(!reply.ok)throw new Error(reply.error.message);return reply.interaction;}};
  const renderer=createRendererHost(rendererOptions);
  return {
    closeEvidence,
    readOnly:false,
    async onReadWebSearch(reportId,offerId){
      const report=reports.get(reportId);if(!report)throw new Error('Report unavailable');
      return webRequest(`/api/web-search/offers/${offerId}?conversation_id=${report.conversation_id}&report_id=${reportId}`);
    },
    async onWebSearch(reportId,offerId,offerVersion){return webRequest('/api/web-search',{
      ...webIdentity(reportId,`search:${reportId}:${offerId}:${offerVersion}`),offer_id:offerId,offer_version:offerVersion});},
    async onKeepLead(reportId,leadId){return webRequest('/api/web-search/keep',{
      ...webIdentity(reportId,`keep:${reportId}:${leadId}`),lead_id:leadId});},
    feedbackFor:run=>[...reports.values()].flatMap(r=>r.feedback??[]).find(f=>f.run_id===run),
    async onFeedback(body){
      const reply=await request<FeedbackEvent>('/api/feedback','POST',body);
      const fresh=await request<Snapshot>(`/api/reports/${body.report_id}`);
      const report=reports.get(body.report_id);if(report)report.feedback=fresh.feedback;
      return newer(reply,fresh.feedback?.find(f=>f.run_id===body.run_id)??reply);
    },
    rendererHost:{...renderer,selectWidget:widget=>{selections.delete(widget.widgetId);},attach:store=>{board=store;for(const w of reports.get(store.getState().reportId)?.widgets??[])store.getState().applyWidget(clientWidget(w));return ()=>{if(board===store){closeEvidence();board=undefined;}};},render:(widget,size)=>renderer.render(widget,{width:Math.max(180,size.width-24),height:Math.max(140,Math.min(220,size.height-170))})},
    layoutRepository:layoutRepository(),
    async loadReport(reportId){const report:Snapshot=await json(`/api/reports/${reportId}`);reports.set(reportId,report);
      // Older snapshots contain display text only, which may be a chip's label.
      // Restore only explicit input metadata; never guess a text request from it.
      for(const message of report.user_messages)if(Object.hasOwn(message,'action')&&Object.hasOwn(message,'answer_to'))
        inputs.set(message.run_id,{action:message.action??null,text:message.text,answerTo:message.answer_to??null});
      for(const p of report.parts){remember(p.part,p.run_id);if(p.display)displays.set(p.run_id,p.display);}
      // An accepted edit has no widget event. A newer snapshot must resolve
      // citations through its checked source receipts, not an older widget run.
      for(const w of report.widgets??[]){const previous=widgets.get(w.widget_id);if(!previous||w.version>=previous.widget.version)widgets.set(w.widget_id,{run:previous?.widget.version===w.version?previous.run:undefined,widget:clientWidget(w)});}
      return {title:report.title,parts:report.parts.map(p=>({part:{...p.part,seq:p.seq},runId:p.run_id})),userMessages:report.user_messages.map(m=>({id:m.id,text:m.text,runId:m.run_id})),cursors:report.cursors};},
    async startReport(question){const start=starts.get(question)??{requestId:crypto.randomUUID()};starts.set(question,start);
      const boot=start.boot??await json('/api/conversations',{client_request_id:start.requestId,title:question.slice(0,120)});start.boot=boot;
      reports.set(boot.report_id,{report_version:0,layout:[],feedback:[],title:question,conversation_id:boot.conversation_id,user_messages:[],parts:[],cursors:{},active_run_ids:[]});
      await submit(boot.report_id,question);starts.delete(question);return boot.report_id;},
    subscribe(reportId,receive,receiveUserMessage){
      const report=reports.get(reportId)!;const controller=new AbortController();const following=new Set<string>();
      // A subscription can be replaced after the previous one consumed a run.
      // Replay the retained journal before continuing from its delivered cursor.
      for(const entry of report.parts)receive({...entry.part,seq:entry.seq},entry.run_id);
      async function follow(run:string){
        if(following.has(run))return;following.add(run);
        let ended=false;
        while(!controller.signal.aborted&&!ended){
          try{
            const response=await fetch(`/api/runs/${run}/events?after_seq=${report.cursors[run]??0}`,{signal:controller.signal});
            await readStream(response,report.cursors[run]??0,async(part,seq)=>{
              controller.signal.throwIfAborted();
              // Clarifications/refusals with no claims are complete in the event.
              // Display is optional enrichment, never a prerequisite for terminal delivery.
              if(part.type==='data-answer'&&part.data.claims.length){
                try{displays.set(run,await request<Display>(`/api/runs/${run}/display`));}
                catch{/* Unresolved claims keep the existing unavailable-value presentation. */}
              }
              controller.signal.throwIfAborted();
              remember(part,run);receive({...part,seq},run);
              report.parts.push({run_id:run,seq,part,display:part.type==='data-answer'?displays.get(run)??null:null});
              if(part.type==='data-run'){ended=true;report.active_run_ids=report.active_run_ids.filter(id=>id!==run);}
            },seq=>{report.cursors[run]=seq;});
            if(!ended)throw new Error('Stream ended before its terminal event');
          }catch{if(!controller.signal.aborted)await new Promise(r=>setTimeout(r,500));}
        }
      }
      const sink={part:receive,user:receiveUserMessage,start:(run:string)=>void follow(run)};
      sinks.set(reportId,sink);
      report.active_run_ids.forEach(run=>void follow(run));
      return ()=>{controller.abort();if(sinks.get(reportId)===sink)sinks.delete(reportId);};
    },
    async onSend(req){const selected=req.selection.map(s=>{
      const hit=widgets.get(s.widgetId);if(!hit||hit.widget.version!==s.version)throw new Error('Stale selection');
      const selection=selections.get(s.widgetId);
      return selection??{kind:'widget' as const,widget_id:s.widgetId,version:s.version,render_hash:String(hit.widget.renderTables.main[0]?.values._vw_render_hash ?? ''),row_ids:[],keys:{},column:null,range:null,passage_id:null,char_span:null};
    });await submit(req.reportId,req.text,selected);},
    async onAnswer(req){if(!board)throw new Error('Report unavailable');await submit(board.getState().reportId,req.answerTo.choiceId,[],req.answerTo.questionId);},
    async onApplyAskPatch(req){await applyPatch(req.reportId,req.action);},
    async onFetch(req,signal){
      const report=reports.get(req.reportId);if(!report)throw new Error('Report unavailable');
      const key=JSON.stringify([req.reportId,req.offerId]);
      const requestId=fetchAttempts.get(key)??crypto.randomUUID();fetchAttempts.set(key,requestId);
      return requestFetch({conversation_id:report.conversation_id,offer_id:req.offerId,request_id:requestId},signal);
    },
    async onFetchStatus(req,signal){
      const report=reports.get(req.reportId);if(!report)throw new Error('Report unavailable');
      return readFetch(report.conversation_id,req.offerId,signal);
    },
    readRunDetails:run=>json(`/api/runs/${encodeURIComponent(run)}/details`),
    displayFor:run=>displays.get(run),
    onEvidence:(id,run)=>{const selected=run??sourceRuns.get(id);if(selected)void open([id],selected);},
    onBoundValue:(segment,run)=>{
      const pinned=[...widgets.values()].filter(hit=>hit.run===run&&answerWidgets.get(run)?.some(ref=>ref.widgetId===hit.widget.widgetId&&ref.version===hit.widget.version)
        &&board?.getState().displayed[hit.widget.widgetId]===hit.widget.version).map(hit=>hit.widget);
      const found=boundMark(segment,pinned);
      if(found){selections.set(found.selection.widget_id,found.selection);board?.getState().select({widgetId:found.selection.widget_id,version:found.selection.version});}
      if(segment.evidence_ids?.length)void open(segment.evidence_ids,run,segment.calculation,found?.marks??[]);
    },
    async onStop(run){await json(`/api/runs/${run}/cancel`,{});},
    async onRetry(run,reportId){const previous=inputs.get(run);
      if(!previous)throw new Error('This saved turn cannot be retried. Choose an offered alternative or send a new question.');
      if(previous?.action)await applyPatch(reportId,clientAction(previous.action));
      else if(previous)await submit(reportId,previous.text,[],previous.answerTo);},
  };
}
