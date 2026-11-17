import type {ClientStreamPart, StreamChatRequest} from '../generated/contracts';

// Aliases of the store's generated contract, never a second wire schema.
export type Understood = Extract<ClientStreamPart, {type: 'data-understood'}>['data'];
export type Corrections = Extract<ClientStreamPart, {type: 'data-corrections'}>['data'];
export type Assumptions = Extract<ClientStreamPart, {type: 'data-assumptions'}>['data'];
export type Suggestions = Extract<Extract<ClientStreamPart, {type: 'data-suggestions'}>['data'], {kind: 'ask_patch'}>;
export type ChipAction = Corrections['items'][number]['undo'];
export type WireChipAction = Extract<StreamChatRequest, {action: {kind: 'ask_patch'}}>['action'];
export type ApplyAskPatch = (request: {reportId: string; action: ChipAction}) => Promise<void> | void;
export type Interpretation = {understood?: Understood; corrections?: Corrections; assumptions?: Assumptions; suggestions?: Suggestions};

function closed(value: unknown, fields: string[]): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === fields.length && fields.every(field => Object.hasOwn(value, field));
}
const uuid = (value: unknown): value is string => typeof value === 'string'
  && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);

export function isChipAction(value: unknown): value is ChipAction {
  return closed(value, ['kind', 'storedAskRef', 'patchRef']) && value.kind === 'ask_patch' && uuid(value.patchRef)
    && closed(value.storedAskRef, ['askId', 'version']) && uuid(value.storedAskRef.askId)
    && Number.isSafeInteger(value.storedAskRef.version) && Number(value.storedAskRef.version) >= 1;
}
export function wireAction(action: ChipAction): WireChipAction {
  if (!isChipAction(action)) throw new Error('This action is unavailable. Reopen the report.');
  return {kind: 'ask_patch', stored_ask_ref: {ask_id: action.storedAskRef.askId, version: action.storedAskRef.version}, patch_ref: action.patchRef};
}
export function clientAction(action: WireChipAction): ChipAction {
  const result = {kind: action.kind, storedAskRef: {askId: action.stored_ask_ref.ask_id, version: action.stored_ask_ref.version}, patchRef: action.patch_ref};
  if (!isChipAction(result)) throw new Error('This saved action is unavailable.');
  return result;
}
export function interpretation(parts: ClientStreamPart[]): Interpretation {
  const result: Interpretation = {};
  for (const part of parts) switch (part.type) {
    case 'data-understood': result.understood = part.data; break;
    case 'data-corrections': result.corrections = part.data; break;
    case 'data-assumptions': result.assumptions = part.data; break;
    case 'data-suggestions': if ('kind' in part.data && part.data.kind === 'ask_patch') result.suggestions = part.data; break;
  }
  return result;
}
