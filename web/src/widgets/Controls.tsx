'use client';
import React, { useRef, useState } from 'react';
import type { WidgetControlEdit, WidgetSpecView } from '../generated/contracts';

export type ControlAction = Pick<WidgetControlEdit, 'widget_id' | 'kind' | 'preset' | 'base_period'> & {base_version: number};
export type ControlsProps = {
  widgetId: string; version: number; preset: WidgetSpecView['preset']; allowedPresets: WidgetSpecView['preset'][];
  basePeriod?: string; basePeriods?: string[];
  onEdit: (action: ControlAction) => Promise<void>;
  onUndo?: (action: {widget_id: string; base_version: number; scope: 'turn' | 'call'}) => Promise<void>;
  undoScope?: 'turn' | 'call';
};
const labels = {key_number: 'Key number', line: 'Line', bar: 'Bar', table: 'Table', source_comparison: 'Source comparison'};

export function Controls(props: ControlsProps) {
  const [pending, setPending] = useState(false), [error, setError] = useState('');
  const busy = useRef(false);
  async function send(action: () => Promise<void>) {
    if (busy.current) return;
    busy.current = true; setPending(true); setError('');
    try { await action(); } catch (e) { setError(e instanceof Error ? e.message : 'The edit could not be saved.'); }
    finally {busy.current = false; setPending(false);}
  }
  return <div className="vw-controls" aria-busy={pending}>
    <label>View <select aria-label="View" value={props.preset} disabled={pending}
      onChange={e => {const preset = e.target.value as WidgetSpecView['preset'];
        if (preset !== props.preset) void send(() => props.onEdit({widget_id: props.widgetId, base_version: props.version,
          kind: 'view', preset, base_period: null}));}}>
      {props.allowedPresets.map(preset => <option key={preset} value={preset}>{labels[preset]}</option>)}
    </select></label>
    {props.basePeriod && <label>Base period <select aria-label="Base period" value={props.basePeriod} disabled={pending}
      onChange={e => {const base_period = e.target.value;
        if (base_period !== props.basePeriod) void send(() => props.onEdit({widget_id: props.widgetId, base_version: props.version,
          kind: 'base_period', preset: null, base_period}));}}>
      {[...new Set([props.basePeriod, ...(props.basePeriods ?? [])])].map(period => <option key={period}>{period}</option>)}
    </select></label>}
    {props.onUndo && <button type="button" disabled={pending} onClick={() => void send(() => props.onUndo!({
      widget_id: props.widgetId, base_version: props.version, scope: props.undoScope ?? 'turn'}))}>Undo</button>}
    {pending && <span role="status">Updating…</span>}
    {error && <span role="alert">{error}</span>}
  </div>;
}
