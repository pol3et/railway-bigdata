import type { ReactNode } from 'react';
import type { ClientStreamPart, StreamClientWidget, StreamClientAnswer, StreamClientQuestion,
  CellView, DocumentRead, StreamChatRequestMessage } from '../generated/contracts';

// Wire types belong to C; this file only names shell state and composition ports.
export type WidgetPart = StreamClientWidget;
export type AnswerPart = StreamClientAnswer;
export type QuestionPart = StreamClientQuestion;
export type ShellPart = ClientStreamPart & { seq?: number };
export type AnswerBindings = {
  value(ref: AnswerPart['claims'][number]['valueRefs'][number]): CellView | undefined;
  quote(ref: AnswerPart['claims'][number]['quoteRefs'][number]): DocumentRead | undefined;
};
export type { ReportWorkspaceLayoutItem as LayoutItem, ReportWorkspaceLayout as ReportLayout,
  ReportWorkspaceLayoutPut as ReportLayoutPut } from '../generated/contracts';
import type { ReportWorkspaceLayout as ReportLayout, ReportWorkspaceLayoutPut as ReportLayoutPut } from '../generated/contracts';
export type LayoutRepository = {
  load(reportId: string): Promise<ReportLayout>;
  save(reportId: string, request: ReportLayoutPut): Promise<ReportLayout>;
};
export type RendererHost = {
  attach?(store: import('./store').BoardStore): () => void;
  supports(preset: string, irVersion?: number): boolean;
  render(widget: WidgetPart, size: { width: number; height: number }): ReactNode;
  skeleton?(widget: WidgetPart): ReactNode;
  controls?(widget: WidgetPart): ReactNode;
};
export type WidgetEntry = { current: WidgetPart; lastGood?: WidgetPart };
export type Selection = { widgetId: string; version: number };
export type UserMessage = StreamChatRequestMessage & { runId: string };
export type AnswerTo = { answerTo: { questionId: string; choiceId: string } };
export type SendRequest = { text: string; reportId: string; selection: Selection[] };
