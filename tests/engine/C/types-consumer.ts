import type {
  StatsQueryArguments, RequestContext, Value, Answer, StreamClientSource,
  StreamClientAnswer, ViewIR, ProcessorManifest, WidgetPrimitivePatch,
} from "../../../web/src/generated/contracts";
import type { ViewModule } from "../../../web/src/generated/view-module";

const query: StatsQueryArguments = {
  metric_id: "rail.passenger_km", binding_id: null, geo: ["HU", "AT"],
  frequency: "A", period_from: "2010", period_to: "2023", rollup_to: null,
  dim1: null, values1: [], dim2: null, values2: [], group_by: ["geo"],
  other_publishers: "none", as_of: null,
};
// @ts-expect-error Scope must never be in a model-facing argument object.
const forged: StatsQueryArguments = { ...query, workspace_id: "forged" };
// @ts-expect-error Deferred as-of dates cannot silently enable a future feature.
const historical: StatsQueryArguments = { ...query, as_of: "2026-01-01" };
// @ts-expect-error Every nullable argument remains required.
const incomplete: StatsQueryArguments = { metric_id: "rail.passenger_km" };
const value: Value = {value: "0.10", value_status: "observed", cell_flags: [],
  missing_reason: null, missing_detail: null, flags: []};
// @ts-expect-error Decimal values must never become binary floating-point numbers.
const binary: Value = { ...value, value: 0.1 };
// @ts-expect-error Partial is a flag, not a value status.
const partial: Value = { ...value, value_status: "partial" };
declare const source: StreamClientSource;
const strength: string = source.strength;
declare const answer: StreamClientAnswer;
const resolvedText: string = answer.claims[0].text;
const quoteStart: number = answer.claims[0].quoteRefs[0].start;
const blocked: string[] = answer.verdicts[0].blockedByLinks;
declare const context: RequestContext;
declare const modelAnswer: Answer;
declare const ir: ViewIR;
declare const module: ViewModule;
declare const processor: ProcessorManifest;
void [query, value, strength, resolvedText, quoteStart, blocked, context, modelAnswer, ir, module, processor];

const emptyPatch: WidgetPrimitivePatch = {op: 'add', item_id: 'main', path: '/view/ir/map', value: {}};
const numericPatch: WidgetPrimitivePatch = {op: 'replace', item_id: 'view', path: '/view/slots/decimals', value: 2};
// @ts-expect-error An empty-object patch must not admit an arbitrary encoding object.
const objectPatch: WidgetPrimitivePatch = {op: 'replace', item_id: 'main', path: '/view/ir', value: {arbitrary: true}};
