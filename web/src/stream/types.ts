import type { CellView, StreamWidget, ClientStreamPart, FeedbackEvent, ReportWorkspaceLayoutItem } from '../generated/contracts';
import type {WireChipAction} from './agentic';
export type Segment = {kind:'text'|'value'|'quote';text:string;evidence_ids?:string[];ref?:unknown;cell?:CellView;unit_code?:string|null;calculation?:unknown};
export type Display = {version?:'statistics-display/1';claims:{claim_id:string;segments:Segment[]}[]};
export type Snapshot = {run_details?:Record<string,import('../conversation/RunReceipt').RunDetails>;widgets?:StreamWidget[];report_version:number;layout:ReportWorkspaceLayoutItem[];feedback:FeedbackEvent[];title:string;conversation_id:string;user_messages:{id:string;text:string;run_id:string;action?:WireChipAction|null;answer_to?:string|null}[];
  parts:{run_id:string;seq:number;part:ClientStreamPart;display:Display|null}[];cursors:Record<string,number>;active_run_ids:string[]};
export type Inspection = {guards?:import('../conversation/RunReceipt').GuardReceipt[];captures:Record<string,any>[];documents?:import('../evidence/PassageView').DocumentInspection[];calculation?:unknown;unavailableSources?:number;
 loading?:boolean;opener?:HTMLElement|null;retry?:()=>void};
