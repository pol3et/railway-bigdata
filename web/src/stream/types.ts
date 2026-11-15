import type { CellView, ClientStreamPart, StreamWidget } from '../generated/contracts';
export type Segment = {kind:'text'|'value'|'quote';text:string;evidence_ids?:string[];ref?:unknown;cell?:CellView;calculation?:unknown};
export type Display = {claims:{claim_id:string;segments:Segment[]}[]};
export type Snapshot = {widgets?:StreamWidget[];title:string;conversation_id:string;user_messages:{id:string;text:string;run_id:string}[];
  parts:{run_id:string;seq:number;part:ClientStreamPart;display:Display|null}[];cursors:Record<string,number>;active_run_ids:string[]};
export type Inspection = {captures:Record<string,any>[];calculation?:unknown};
