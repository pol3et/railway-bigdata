// Synthetic stream fixtures only. No runtime imports this module.
import type {AnswerPart, QuestionPart, ShellPart} from '../board/types';
import type {ChipAction, Suggestions} from './agentic';

export const reportId = '00000000-0000-4000-8000-000000000071';
export const conversationId = '00000000-0000-4000-8000-000000000072';
export const runId = '00000000-0000-4000-8000-000000000073';
export const action: ChipAction = {kind: 'ask_patch',
  storedAskRef: {askId: '00000000-0000-4000-8000-000000000074', version: 1},
  patchRef: '00000000-0000-4000-8000-000000000075'};
export const wireAction = {kind: 'ask_patch' as const,
  stored_ask_ref: {ask_id: '00000000-0000-4000-8000-000000000074', version: 1},
  patch_ref: '00000000-0000-4000-8000-000000000075'};
export const alternative = {id: 'eu', label: 'EU members only', consequence: 'Use the held member countries', action};
export const suggestions: Suggestions = {kind: 'ask_patch', items: [alternative,
  {id: 'period', label: 'Compare 2010 to 2014 instead', consequence: '', action: {...action, patchRef: '00000000-0000-4000-8000-000000000076'}},
  {id: 'top', label: 'Top 10 only', consequence: '', action: {...action, patchRef: '00000000-0000-4000-8000-000000000077'}}]};
export const answer: AnswerPart = {status: 'completed', answerType: 'series', reason: null,
  claims: [{id: 'focus-claim', text: 'Unsafe 999', relation: 'observed', valueRefs: [], quoteRefs: [], evidenceIds: ['evidence'], corroboratedBy: [], independence: null},
    {id: 'focus-native-not-selected', text: 'Unsafe 777', relation: 'observed', valueRefs: [], quoteRefs: [], evidenceIds: [], corroboratedBy: [], independence: null}],
  verdicts: [], coverage: [], limitations: [], widgetRefs: [], nextActions: [], question: null};
export const display = {claims: [{claim_id: 'focus-claim', segments: [{kind: 'text' as const, text: 'Austria: '},
  {kind: 'value' as const, text: '17.250', evidence_ids: ['evidence']}]},
  {claim_id: 'focus-native-not-selected', segments: [{kind: 'text' as const, text: 'Other checked claim'}]}]};
export const question: Extract<QuestionPart, {kind: 'ask_patch'}> = {kind: 'ask_patch', questionId: '00000000-0000-4000-8000-000000000078', text: 'Choose a country to compare.',
  options: [alternative, {...alternative, id: 'all', label: 'All reporting countries', action: suggestions.items[1].action}],
  allowFreeText: false, targetWidgetId: null};
export function parts(): ShellPart[] {
  return [
    {type: 'data-understood', id: `ud:${runId}`, data: {storedAskRef: action.storedAskRef,
      text: 'Rail passengers, Hungary and Austria, 2010 to 2015, yearly.',
      notApplied: [{text: 'High-speed breakdown is not held.', why: 'no_such_breakdown'}], focusClaimIds: ['focus-claim']}},
    {type: 'data-corrections', id: `cr:${runId}`, data: {items: [{id: 'typo', text: "Read 'hungurary' as Hungary.", undo: action}]}},
    {type: 'data-assumptions', id: `as:${runId}`, data: {items: [{id: 'scope', text: 'All reporting countries with a published value.', material: true, alternatives: [alternative]}]}},
    {type: 'data-suggestions', id: `sg:${runId}`, data: suggestions},
    {type: 'data-answer', id: `a:${runId}`, data: answer},
    {type: 'data-run', id: `r:${runId}`, data: {status: 'completed', widgetIds: [], finishReason: '', latencyMs: 1, firstWidgetMs: null, spendMicros: null, budget: 'reserved'}},
  ];
}
export function snapshot() {
  return {report_version: 0, layout: [], feedback: [], title: 'Synthetic chip fixture', conversation_id: conversationId,
    user_messages: [{id: 'original-message', text: 'Compare rail passengers in hungurary and Austria.', run_id: runId, action: null, answer_to: null}],
    parts: parts().map((part, i) => ({run_id: runId, seq: i + 1, part, display: part.type === 'data-answer' ? display : null})),
    cursors: {[runId]: 6}, active_run_ids: []};
}
