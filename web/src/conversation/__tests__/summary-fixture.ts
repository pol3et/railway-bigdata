// Synthetic Hungary seam fixture. No runtime imports or live/model requests.
import type {StreamClientAnswer, StatisticsSummary, StreamClientChipAction, WebSearchSearchView, WebSearchReceipt} from '../../generated/contracts';

export const reportId='00000000-0000-4000-8000-000000000071';
export const action:StreamClientChipAction={kind:'ask_patch',storedAskRef:{askId:'00000000-0000-4000-8000-000000000074',version:1},patchRef:'00000000-0000-4000-8000-000000000075'};
export const commonAction:StreamClientChipAction={...action,patchRef:'00000000-0000-4000-8000-000000000076'};
export const returnAction:StreamClientChipAction={...action,patchRef:'00000000-0000-4000-8000-000000000077'};
export const evidenceId='00000000-0000-4000-8000-000000000081';
export const webOfferId='00000000-0000-4000-8000-000000000082';
const ref={ref:'v1',handle:'result-hu',row_id:'HU:2014',column:'value'};
type Resolved=StatisticsSummary['sentences'][number]['segments'][number];
const value=(field:Extract<Resolved,{kind:'value_ref'}>['field'],text:string):Resolved=>({kind:'value_ref',field,text,ref,evidence_ids:[evidenceId]});
export const summary:StatisticsSummary={version:'statistics-summary/1',source:'model',draft:{version:'summary-draft/1',sentences:[{fact_id:'hu-2014',form:'value_first',segments:[
  {kind:'text',text:'For ',ref:null},{kind:'value_ref',text:null,ref:'subject'},{kind:'text',text:', ',ref:null},
  {kind:'value_ref',text:null,ref:'metric'},{kind:'text',text:' was ',ref:null},{kind:'value_ref',text:null,ref:'value'},
  {kind:'text',text:' ',ref:null},{kind:'value_ref',text:null,ref:'unit'},{kind:'text',text:' in ',ref:null},
  {kind:'value_ref',text:null,ref:'period'},{kind:'text',text:'.',ref:null},{kind:'value_ref',text:null,ref:'qualification'},
  {kind:'citation_ref',text:null,ref:'evidence'}]}]},sentences:[{fact_id:'hu-2014',segments:[
  {kind:'text',text:'For '},value('subject','Hungary'),{kind:'text',text:', '},value('metric','rail passengers'),
  {kind:'text',text:' was '},value('value','145,500.125'),{kind:'text',text:' '},value('unit','thousand passengers'),
  {kind:'text',text:' in '},value('period','2014'),{kind:'text',text:'.'},value('qualification',''),
  {kind:'citation_ref',evidence_ids:[evidenceId]}]}]};
export function hungaryAnswer():StreamClientAnswer {
 const gap:NonNullable<StreamClientAnswer['coverage'][number]['gap']>={version:'statistics-gap/1',metricId:'rail.passengers',metricLabel:'Rail passengers',geo:'HU',bindingId:'eurostat-passengers',bindingVersionId:'binding-v1',publisher:'Eurostat',frequency:'A',missingReason:'suppressed',ranges:[{from:'2015',to:'2020'}],cells:Array.from({length:6},(_,i)=>({period:String(2015+i),field:'value',handle:'result-hu',rowId:`HU:${2015+i}`,missingReason:'suppressed',missingDetail:'Withheld by publisher',cellFlags:[]}))};
 const addresses=gap.cells.map(c=>({metricId:gap.metricId,geo:gap.geo,bindingId:gap.bindingId!,period:c.period,field:c.field}));
 const common={version:'statistics-gap-offer/1' as const,geos:['HU'],frequency:'A' as const,ranges:gap.ranges,addresses};
 return {status:'partial',reason:null,answerType:'series',claims:[],verdicts:[],coverage:[{scope:'Hungary rail passengers',state:'partial',detail:'Eurostat suppressed these values.',fetchCandidates:[],gap}],limitations:[],widgetRefs:[],question:null,summary:structuredClone(summary),
 gapOffers:{version:'statistics-gap-offers/1',items:[
  {metadata:{...common,kind:'separate_source',label:"See Hungary in KSH's own unit",consequence:'Open a separate view; the original gaps remain.',publisher:'KSH',definition:'Interurban passengers, in million passengers.',bindingId:'ksh-interurban'},action,webOfferId:null},
  {metadata:{...common,kind:'common_interval',label:'Compare the shared years 2010–2014',consequence:'Both countries have reported values throughout these years.',publisher:'Eurostat',definition:'Same publisher and reporting definition.',bindingId:'eurostat-passengers',geos:['AT','HU'],ranges:[{from:'2010',to:'2014'}],addresses:[]},action:commonAction,webOfferId:null},
  {metadata:{...common,kind:'web_discovery',label:'Search the web for missing rail passengers',consequence:'Search public sources with your consent. Results are untrusted leads, not chart values.',publisher:'Eurostat',definition:'No held alternative covers this gap.',bindingId:'eurostat-passengers'},action:null,webOfferId}
 ]},nextActions:[{kind:'search_web',label:'Search the web',ref:webOfferId}]};
}
export function linkedAnswer():StreamClientAnswer {
 const answer=hungaryAnswer();
 for(const sentence of answer.summary!.sentences){sentence.fact_id='hu-ksh-2020';for(const segment of sentence.segments){
  if(segment.kind!=='text')segment.evidence_ids=['00000000-0000-4000-8000-000000000083'];
  if(segment.kind==='value_ref'){
   segment.ref={...segment.ref,handle:'result-ksh',row_id:'HU:2020'};
   if(segment.field==='value')segment.text='131.5';
   if(segment.field==='unit')segment.text='million passengers';
   if(segment.field==='period')segment.text='2020';
   if(segment.field==='metric')segment.text='interurban rail passengers';
  }
 }}
 answer.summary!.draft.sentences[0].fact_id='hu-ksh-2020';
 return {...answer,status:'completed',coverage:[],gapOffers:undefined,nextActions:[],linkedView:{version:'statistics-linked-view/1',parentRef:action.storedAskRef,publisher:'KSH',definition:'Interurban passengers, in million passengers.',returnAction}};
}
export const webView:WebSearchSearchView={offer:{offer_id:webOfferId,offer_version:1,source_run_id:reportId,answer_hash:'a'.repeat(64),query:{query:'Hungary rail passengers 2015–2020',preferred_domains:[],start_date:null,end_date:null},policy_sha256:'b'.repeat(64)},availability:'available',attempts:[],keeps:[],budget:{provider:'duckduckgo',call_credits:0,session_remaining:3,campaign_remaining:0,campaign_searches_remaining:3,reserved_credits:0}};
export const webReceipt:WebSearchReceipt={attempt_id:reportId,status:'empty',leads:[],usage:{reserved_credits:0,reported_credits:0,usage_known:true,latency_ms:1,provider_result_count:0,result_count:0,rejected_count:0},error:null};
