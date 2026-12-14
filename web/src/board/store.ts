import { createStore } from 'zustand/vanilla';
import { appendItem, constrain, isLayout } from './layout';
import type { LayoutItem, LayoutRepository, ReportLayoutPut, Selection, ShellPart, UserMessage, WidgetEntry, WidgetPart } from './types';
import { createHistoryState, type HistoryRepository, type HistoryState } from './history-store';

type StoredPart = ShellPart & { runId: string };
type Slot = { runId: string; label: string; elapsedMs: number; status: string;
  placement?: {mode: 'append'|'after'|'replace'; anchorWidgetId: string|null}|null;
  completed?: number | null; total?: number | null };
export type BoardState = HistoryState & {
  reportId: string; widgets: Record<string, WidgetEntry>; slots: Record<string, Slot>;
  parts: Record<string, StoredPart>; layout: LayoutItem[]; choices: Record<string, string>;
  userMessages: Record<string, UserMessage>;
  selection: Selection | null; activeRuns: Record<string, boolean>;
  liveRuns: Record<string, boolean>; liveWidgets: Record<string, number>;
  saveState: 'saved' | 'saving' | 'retrying' | 'unavailable' | 'conflict' | 'paused';
  approvalRevision: number; refreshApprovals(): void;
  reportVersion: number; storageFailed: boolean; displayed: Record<string, number>;
  setDisplayed(id: string, version?: number): void;
  reloadLayout(): Promise<void>; applyDraft(): void;
  applyWidget(widget: WidgetPart): void;
  applyPart(part: ShellPart, runId: string, origin?: 'live' | 'replay'): void;
  applyUserMessage(message: UserMessage): void;
  choose(questionId: string, choiceId: string): void;
  select(selection: Selection | null): void;
  changeLayout(layout: LayoutItem[], gesture?:boolean): void;
  loadLayout(): Promise<void>;
};
export type BoardStore = ReturnType<typeof createBoardStore>;

export function createBoardStore(options: { reportId: string; layoutRepository?: LayoutRepository;
  historyRepository?: HistoryRepository;
  choices?: Record<string, string>; userMessages?: UserMessage[];
  draftStorageUnavailable?: boolean;
  draftStorage?: Pick<Storage, 'getItem' | 'setItem' | 'removeItem'> }) {
  let saveTimer: ReturnType<typeof setTimeout> | undefined;
  let revision = 0;
  type Draft = ReportLayoutPut & { schema_version: 1 };
  let pending: Draft | undefined;
  let inFlight: Draft | undefined;
  let sending = false;
  let paused = false;
  const makeDraft = (layout: LayoutItem[], base: number): Draft => ({schema_version:1,base_version:base,client_request_id:crypto.randomUUID(),layout:layout.map(i=>({...i}))});
  let disposed = false;
  let retryDelay = 1000;
  const seenPayloads = new Map<string, Set<string>>();
  const key = `rail-layout:${options.reportId}`;
  const repository = options.layoutRepository;
  const draft = options.draftStorage;
  let disposeHistory: (()=>void) | undefined;
  const store = createStore<BoardState>((set, get) => {
    const persist = () => {
      try {
        for (const [suffix,value] of [['',pending],[':inflight',inFlight]] as const) {
          if(value) draft?.setItem(key+suffix,JSON.stringify(value)); else draft?.removeItem(key+suffix);
        }
      } catch { set({storageFailed:true}); }
    };
    const merge = (layout: LayoutItem[]) => {
      const result=layout.map(i=>({...i}));
      for(const entry of Object.values(get().widgets)) if(!result.some(i=>i.item_id===entry.current.widgetId)) result.push(appendItem(result,entry.current));
      return result;
    };
    let saving:Promise<void>|undefined;
    const save = ():Promise<void> => {
      if(saving)return saving;
      saving=saveOnce().finally(()=>{saving=undefined;});return saving;
    };
    const saveOnce = async () => {
      if (disposed || sending || paused) return;
      if (!repository) { set({saveState:'unavailable'}); return; }
      if(!inFlight){inFlight=pending;pending=undefined;}
      if(!inFlight)return;
      persist();sending=true;set({saveState:'saving'});
      const dispatched=inFlight;
      try {
        const {schema_version:_,...request}=dispatched;
        const reply=await repository.save(options.reportId,request);
        if(disposed)return;
        set({reportVersion:Math.max(get().reportVersion,reply.report_version)});
        inFlight=undefined;retryDelay=1000;
        if(pending){
          if(pending.base_version!==get().reportVersion){paused=true;set({saveState:'conflict'});}
          else set({saveState:'saving'});
        } else set({saveState:'saved'});
        persist();
        if(options.historyRepository)await get().loadHistory();
      } catch(error) {
        if(disposed)return;
        const status=(error as {status?:number}).status;
        if(status===409){paused=true;set({saveState:'conflict'});}
        else if(status && status!==503 && status!==504){paused=true;set({saveState:'paused'});}
        else {set({saveState:'retrying'});saveTimer=setTimeout(save,retryDelay);retryDelay=Math.min(retryDelay*2,30000);}
      } finally {
        sending=false;
        if(!disposed&&!paused&&!inFlight&&pending)saveTimer=setTimeout(save,3000);
      }
    };
    const history=createHistoryState({reportId:options.reportId,repository:options.historyRepository,get,set,disposed:()=>disposed,
      discard(){clearTimeout(saveTimer);pending=undefined;inFlight=undefined;paused=false;persist();},
      async flush(){
        clearTimeout(saveTimer);
        if(pending||inFlight||sending)await save();
        if(pending&&!paused)await save();
        clearTimeout(saveTimer);
        if(pending||inFlight||paused)throw new Error('Layout has not been saved');
      }});
    disposeHistory=history.dispose;
    return {
      ...history.state,
      reportId: options.reportId, widgets: {}, slots: {}, parts: {}, layout: [], choices: { ...options.choices },
      userMessages: Object.fromEntries((options.userMessages ?? []).map(message => [message.id, message])),
      approvalRevision: 0, refreshApprovals() { set({approvalRevision:get().approvalRevision+1}); },
      selection: null, activeRuns: {}, liveRuns: {}, liveWidgets: {}, reportVersion:0, storageFailed:options.draftStorageUnavailable??false, displayed:{}, saveState: repository ? 'saved' : 'unavailable',
      applyWidget(widget) {
        if (disposed) return;
        if(get().historyPreview!==null){void get().loadHistory();return;}
        const state=get(),old=state.widgets[widget.widgetId];
        if(old && widget.version<old.current.version)return;
        const lastGood=old?.current.state==='ready'?old.current:old?.lastGood;
        const existing=state.layout.some(i=>i.item_id===widget.widgetId);
        set({widgets:{...state.widgets,[widget.widgetId]:{current:widget,lastGood}},
          layout:existing?state.layout.map(i=>i.item_id===widget.widgetId?constrain({...i,widget_version:widget.version},widget):i):[...state.layout,appendItem(state.layout,widget)]});
        if(options.historyRepository)void get().loadHistory();
      },
      applyPart(part, runId, origin = 'live') {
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
        // A saved run stays still even when its transport subsequently replays events.
        if (!(runId in state.liveRuns)) patch.liveRuns = {...state.liveRuns, [runId]: origin === 'live'};
        if (part.type === 'data-widget') {
          const widget = part.data;
          const old = state.widgets[widget.widgetId];
          if (state.historyPreview===null&&(!old || widget.version >= old.current.version)) {
            const lastGood = old?.current.state === 'ready' ? old.current : old?.lastGood;
            patch.widgets = { ...state.widgets, [widget.widgetId]: { current: widget, lastGood } };
            if (origin === 'live' && (state.liveRuns[runId] ?? true) && !old?.lastGood
              && (!old || old.current.state === 'loading') && widget.state === 'ready') {
              patch.liveWidgets = {...state.liveWidgets, [widget.widgetId]: widget.version};
            }
            const existing = state.layout.find(item => item.item_id === widget.widgetId);
            patch.layout = existing ? state.layout.map(item => item.item_id === widget.widgetId
              ? constrain({ ...item, widget_version: widget.version }, widget) : item)
              : [...state.layout, appendItem(state.layout, widget)];
            patch.slots = Object.fromEntries(Object.entries(state.slots).filter(([id]) => id !== `${runId}:${widget.slotId}` && id !== `${runId}:pending`));
          }
        } else if (part.type === 'data-progress') {
          if (Object.values(state.parts).some(p => p.runId === runId && p.type === 'data-run')) {
            set({ parts });
            return;
          }
          const concreteSlot = Object.keys(state.slots).some(id=>id.startsWith(`${runId}:`) && id!==`${runId}:pending`);
          if ((part.data.slotId || !concreteSlot) && !Object.values(state.parts).some(p => p.runId === runId && p.type === 'data-widget'
            && (!part.data.slotId || p.data.slotId === part.data.slotId))) {
            const slots = part.data.slotId ? Object.fromEntries(Object.entries(state.slots).filter(([id])=>id!==`${runId}:pending`)) : state.slots;
            patch.slots = { ...slots, [`${runId}:${part.data.slotId ?? 'pending'}`]: { ...part.data, runId } };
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
        if(part.type==='data-run'&&options.historyRepository)void get().loadHistory(!pending&&!inFlight);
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
      setDisplayed(id,version) {
        if(disposed || get().displayed[id]===version)return;
        const displayed={...get().displayed};if(version===undefined)delete displayed[id];else displayed[id]=version;
        set({displayed});
      },
      changeLayout(layout,gesture=false) {
        if(disposed||get().historyBusy||get().historyPreview!==null||Object.values(get().activeRuns).some(Boolean))return;
        revision++;
        const next=layout.map(item=>{
          const entry=get().widgets[item.item_id];
          const visible=get().displayed[item.item_id];
          const widget=visible!==undefined && entry?.lastGood?.version===visible?entry.lastGood:entry?.current;
          return {...constrain(item,widget),widget_version:visible??item.widget_version};
        });
        pending=makeDraft(next,inFlight ? inFlight.base_version+1 : get().reportVersion);
        set({layout:next,saveState:paused?get().saveState:repository?'saving':'unavailable',
          history:get().history?{...get().history!,redo_to:null}:null});persist();
        clearTimeout(saveTimer);if(repository&&!paused)saveTimer=setTimeout(save,gesture?0:3000);
      },
      async loadLayout() {
        const before=revision;
        let local: unknown;let active: unknown;
        try {local=JSON.parse(draft?.getItem(key)??'null');active=JSON.parse(draft?.getItem(key+':inflight')??'null');}
        catch {set({storageFailed:true});}
        const valid=(v:any):v is Draft=>v?.schema_version===1&&Number.isInteger(v.base_version)&&v.base_version>=0&&typeof v.client_request_id==='string'&&isLayout(v.layout);
        pending=valid(local)?local:undefined;inFlight=valid(active)?active:undefined;
        try {
          const remote=await repository?.load(options.reportId);
          if(disposed||revision!==before)return;
          if(remote && remote.report_version>=get().reportVersion){
            if(options.historyRepository){
              // Conversation events include removed and superseded widgets. Only render
              // pins in the saved report, even if the history snapshot read later fails.
              const widgets:Record<string,WidgetEntry>={};
              for(const pin of remote.layout){
                const entry=get().widgets[pin.item_id];
                const current=[entry?.current,entry?.lastGood,...Object.values(get().parts).flatMap(p=>p.type==='data-widget'?[p.data]:[])]
                  .find(w=>w?.widgetId===pin.item_id&&w.version===pin.widget_version);
                if(current)widgets[pin.item_id]={current};
              }
              set({reportVersion:remote.report_version,layout:remote.layout,widgets});
            }else set({reportVersion:remote.report_version,layout:merge(remote.layout)});
          }
          if(options.historyRepository)await get().loadHistory(true);
          if(disposed||revision!==before)return;
          if(isLayout(local))pending=makeDraft(local,-1);
          if(inFlight){
            set({...(get().reportVersion<=inFlight.base_version+1?{layout:merge(pending?.layout??inFlight.layout)}:{}),saveState:'retrying'});
            void save(); // Resolve the exact receipt before deciding whether a successor is safe.
          } else if(pending){
            paused=pending.base_version!==get().reportVersion;
            set({layout:merge(pending.layout),saveState:paused?'conflict':'saving'});
            if(!paused)saveTimer=setTimeout(save,3000);
          }
        } catch {
          if(disposed||revision!==before)return;
          if(pending||inFlight)set({layout:merge((pending??inFlight)!.layout),saveState:'retrying'});
          else set({saveState:'unavailable'});
          saveTimer=setTimeout(()=>void get().loadLayout(),retryDelay);retryDelay=Math.min(retryDelay*2,30000);
        }
      },
      async reloadLayout() {
        if(sending||!repository)return;
        const remote=await repository.load(options.reportId);
        if(disposed)return;
        if(remote.report_version>=get().reportVersion)set({reportVersion:remote.report_version,layout:merge(remote.layout)});
        paused=true;set({saveState:'conflict'}); // Keep draft until an explicit apply.
      },
      applyDraft() {
        if(sending)return;
        const held=pending??inFlight;if(!held)return;
        pending=makeDraft(merge(held.layout),get().reportVersion);inFlight=undefined;paused=false;
        set({layout:pending.layout,saveState:'saving'});persist();saveTimer=setTimeout(save,3000);
      },
    };
  });
  // Each report has its own store. SSR must see its preloaded recorded parts.
  return { ...store, getInitialState: store.getState, dispose() {
    disposed = true;
    clearTimeout(saveTimer);
    disposeHistory?.();
    seenPayloads.clear();
  } };
}
