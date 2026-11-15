import { createStore } from 'zustand/vanilla';
import { appendItem, constrain, isLayout } from './layout';
import type { LayoutItem, LayoutRepository, Selection, ShellPart, UserMessage, WidgetEntry, WidgetPart } from './types';

type StoredPart = ShellPart & { runId: string };
type Slot = { runId: string; label: string; elapsedMs: number; status: string;
  completed?: number | null; total?: number | null };
export type BoardState = {
  reportId: string; widgets: Record<string, WidgetEntry>; slots: Record<string, Slot>;
  parts: Record<string, StoredPart>; layout: LayoutItem[]; choices: Record<string, string>;
  userMessages: Record<string, UserMessage>;
  selection: Selection | null; activeRuns: Record<string, boolean>;
  saveState: 'saved' | 'saving' | 'retrying' | 'unavailable';
  applyWidget(widget: WidgetPart): void;
  applyPart(part: ShellPart, runId: string): void;
  applyUserMessage(message: UserMessage): void;
  choose(questionId: string, choiceId: string): void;
  select(selection: Selection | null): void;
  changeLayout(layout: LayoutItem[]): void;
  loadLayout(): Promise<void>;
};
export type BoardStore = ReturnType<typeof createBoardStore>;

export function createBoardStore(options: { reportId: string; layoutRepository?: LayoutRepository;
  choices?: Record<string, string>; userMessages?: UserMessage[];
  draftStorage?: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> }) {
  let saveTimer: ReturnType<typeof setTimeout> | undefined;
  let revision = 0;
  let disposed = false;
  let retryDelay = 1000;
  const seenPayloads = new Map<string, Set<string>>();
  const key = `rail-layout:${options.reportId}`;
  const repository = options.layoutRepository;
  const draft = options.draftStorage;
  const store = createStore<BoardState>((set, get) => {
    const save = async () => {
      if (disposed) return;
      const atRevision = revision;
      const layout = get().layout.map(item => ({ ...item }));
      if (!repository) { set({ saveState: 'unavailable' }); return; }
      try {
        await repository.save(options.reportId, layout);
        if (disposed || revision !== atRevision) return;
        retryDelay = 1000;
        try { draft?.removeItem(key); } catch { /* Browser storage can be unavailable. */ }
        set({ saveState: 'saved' });
      } catch {
        if (disposed || revision !== atRevision) return;
        set({ saveState: 'retrying' });
        if (revision === atRevision) {
          saveTimer = setTimeout(save, retryDelay);
          retryDelay = Math.min(retryDelay * 2, 30000);
        }
      }
    };
    return {
      reportId: options.reportId, widgets: {}, slots: {}, parts: {}, layout: [], choices: { ...options.choices },
      userMessages: Object.fromEntries((options.userMessages ?? []).map(message => [message.id, message])),
      selection: null, activeRuns: {}, saveState: repository ? 'saved' : 'unavailable',
      applyWidget(widget) {
        if (disposed) return;
        const state=get(),old=state.widgets[widget.widgetId];
        if(old && widget.version<old.current.version)return;
        const lastGood=old?.current.state==='ready'?old.current:old?.lastGood;
        const existing=state.layout.some(i=>i.item_id===widget.widgetId);
        set({widgets:{...state.widgets,[widget.widgetId]:{current:widget,lastGood}},
          layout:existing?state.layout.map(i=>i.item_id===widget.widgetId?constrain({...i,widget_version:widget.version},widget):i):[...state.layout,appendItem(state.layout,widget)]});
      },
      applyPart(part, runId) {
        if (disposed) return;
        const state = get();
        const partKey = `${runId}:${part.id}`;
        const fingerprint = JSON.stringify({ type: part.type, data: part.data });
        const seen = seenPayloads.get(partKey) ?? new Set<string>();
        if (seen.has(fingerprint)) return;
        const previous = state.parts[partKey];
        if (previous && (JSON.stringify({ ...previous, runId: undefined }) === JSON.stringify(part)
          || (part.seq !== undefined && previous.seq !== undefined && part.seq <= previous.seq))) return;
        seen.add(fingerprint);
        seenPayloads.set(partKey, seen);
        const parts = { ...state.parts, [partKey]: { ...part, runId } };
        const patch: Partial<BoardState> = { parts };
        if (part.type === 'data-widget') {
          const widget = part.data;
          const old = state.widgets[widget.widgetId];
          if (!old || widget.version >= old.current.version) {
            const lastGood = old?.current.state === 'ready' ? old.current : old?.lastGood;
            patch.widgets = { ...state.widgets, [widget.widgetId]: { current: widget, lastGood } };
            const existing = state.layout.find(item => item.item_id === widget.widgetId);
            patch.layout = existing ? state.layout.map(item => item.item_id === widget.widgetId
              ? constrain({ ...item, widget_version: widget.version }, widget) : item)
              : [...state.layout, appendItem(state.layout, widget)];
            patch.slots = Object.fromEntries(Object.entries(state.slots).filter(([id]) => id !== `${runId}:${widget.slotId}`));
          }
        } else if (part.type === 'data-progress') {
          if (Object.values(state.parts).some(p => p.runId === runId && p.type === 'data-run')) {
            set({ parts });
            return;
          }
          if (part.data.slotId && !Object.values(state.widgets).some(w => w.current.slotId === part.data.slotId)) {
            patch.slots = { ...state.slots, [`${runId}:${part.data.slotId}`]: { ...part.data, runId } };
          }
          patch.activeRuns = { ...state.activeRuns, [runId]: true };
        } else if (part.type === 'data-question') {
          patch.slots = Object.fromEntries(Object.entries(state.slots).map(([id, slot]) =>
            [id, slot.runId === runId ? { ...slot, status: 'waiting' } : slot]));
          patch.activeRuns = { ...state.activeRuns, [runId]: false };
        } else if (part.type === 'data-run') {
          patch.slots = Object.fromEntries(Object.entries(state.slots).filter(([, slot]) => slot.runId !== runId));
          patch.activeRuns = { ...state.activeRuns, [runId]: false };
        }
        set(patch);
      },
      applyUserMessage(message) {
        if (!disposed && !get().userMessages[message.id]) set({ userMessages: { ...get().userMessages, [message.id]: message } });
      },
      choose(questionId, choiceId) {
        const question = Object.values(get().parts).find(p => p.type === 'data-question' && p.data.questionId === questionId);
        if (question?.type !== 'data-question' || !question.data.options.some(o => o.id === choiceId)) return;
        set({ choices: { ...get().choices, [questionId]: choiceId } });
      },
      select(selection) { set({ selection }); },
      changeLayout(layout) {
        if (disposed) return;
        revision++;
        const widgets = get().widgets;
        const next = layout.map(item => constrain(item, widgets[item.item_id]?.current));
        set({ layout: next, saveState: repository ? 'saving' : 'unavailable' });
        try { draft?.setItem(key, JSON.stringify(next)); } catch { /* Remote saving still works. */ }
        clearTimeout(saveTimer);
        if (repository) saveTimer = setTimeout(save, 800);
      },
      async loadLayout() {
        const before = revision;
        let locallySaved: unknown;
        try { locallySaved = JSON.parse(draft?.getItem(key) ?? 'null'); } catch { locallySaved = null; }
        try {
          const remote = await repository?.load(options.reportId);
          if (disposed || revision !== before) return;
          const layout = isLayout(locallySaved) ? locallySaved : remote;
          if (isLayout(layout)) set({ layout: layout.map(item => constrain(item, get().widgets[item.item_id]?.current)) });
          if (isLayout(locallySaved)) get().changeLayout(locallySaved);
        } catch {
          if (disposed || revision !== before) return;
          if (isLayout(locallySaved)) set({ layout: locallySaved.map(item => constrain(item)), saveState: 'retrying' });
          else set({ saveState: 'unavailable' });
        }
      },
    };
  });
  // Each report has its own store. SSR must see its preloaded recorded parts.
  return { ...store, getInitialState: store.getState, dispose() {
    disposed = true;
    clearTimeout(saveTimer);
    seenPayloads.clear();
  } };
}
