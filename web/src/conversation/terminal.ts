/** Presentation of typed terminal codes; never classify a user's question. */
import type {AnswerPart} from '../board/types';

export function isCoverageEnding(finishReason?:string,limitation?:AnswerPart['limitation']):boolean {
 const code=finishReason?.split(':',1)[0]??limitation?.code.split(':',1)[0];
 return ['MEASURE_NOT_HELD','UNSUPPORTED_FEATURE','UNSUPPORTED_REQUEST'].includes(code??'')
   ||limitation?.reason==='unsupported_request'||limitation?.reason==='no_accepted_statistics';
}

/** Missing data is not repaired by repeating the same request. */
export function canRetryEnding(finishReason?:string):boolean {
 return ['TIMEOUT','BUDGET_REACHED','CANCELLED','CHECK_FAILED','INVALID_MODEL_OUTPUT',
   'PLANNING_FAILED','NO_VALID_OPTIONS','NO_PROGRESS','MODEL_UNAVAILABLE','MODEL_UNQUALIFIED',
   'CONFIGURATION_MISSING','TOOL_UNAVAILABLE','STORAGE_UNAVAILABLE','USAGE_UNKNOWN'].includes(finishReason?.split(':',1)[0]??'');
}

export const terminalMessages:Record<string,string>={
 TIMEOUT:'The analysis reached its time limit. Retry or narrow the question.',
 BUDGET_REACHED:'The turn reached its work or spending limit. Retry with a narrower question or choose a saved option.',
 CANCELLED:'The analysis was cancelled. Ask again to continue.',
 CHECK_FAILED:'The proposed result failed its checks. Retry or narrow the question.',
 INVALID_MODEL_OUTPUT:'The model did not produce a valid plan. Retry or clarify the measure, countries and period.',
 PLANNING_FAILED:'The proposed plan could not be validated. Try a narrower question.',
 NO_VALID_OPTIONS:'The proposed alternatives could not be validated. Try a narrower question.',
 NO_PROGRESS:'Planning stopped because it was not making progress. Try a narrower question.',
 NO_EVIDENCE:'No checked answer was produced. Choose another measure or clarify the scope.',
 MODEL_UNAVAILABLE:'The analysis model is unavailable. Retry or choose a saved option.',
 MODEL_UNQUALIFIED:'The model is not qualified for this analysis. Choose a saved option or retry after qualification.',
 CONFIGURATION_MISSING:'The analysis service is not configured. Choose a saved option or retry after setup.',
 TOOL_UNAVAILABLE:'The requested tool is unavailable. Retry after the service recovers.',
 STORAGE_UNAVAILABLE:'The saved data service is unavailable. Try again later.',
 USAGE_UNKNOWN:'Model usage could not be confirmed. Choose a saved option or retry after the service recovers.',
 STALE_VERSION:'The saved reading changed. Choose its current version and ask again.',
 UNSUPPORTED_FEATURE:'This operation is not supported. Choose a supported alternative or narrow the question.',
 UNSUPPORTED_REQUEST:'This request is not supported. Choose a supported alternative or narrow the question.',
};
