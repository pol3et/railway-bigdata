'use client';
import React, {useRef, useState} from 'react';
import {isChipAction, type ApplyAskPatch, type ChipAction} from '../stream/agentic';

export function ActionChip({action, label, consequence, reportId, onApplyAskPatch, pending = false, onAccepted}: {
  action: ChipAction; label: string; consequence?: string; reportId: string;
  onApplyAskPatch?: ApplyAskPatch; pending?: boolean; onAccepted?: () => void;
}) {
  const lock = useRef(false);
  const [sending, setSending] = useState(false), [error, setError] = useState('');
  async function apply() {
    if (!onApplyAskPatch || pending || lock.current || !isChipAction(action)) return;
    lock.current = true; setSending(true); setError('');
    try {await onApplyAskPatch({reportId, action}); onAccepted?.();}
    catch (e) {setError(e instanceof Error ? e.message : 'This action could not be sent. Try again.');}
    finally {lock.current = false; setSending(false);}
  }
  return <span className="ask-chip-control">
    <button type="button" className="chip ask-action" disabled={!onApplyAskPatch || pending || sending || !isChipAction(action)}
      onClick={() => void apply()}>{sending&&<span className="chip-pending" aria-hidden="true">…</span>}<span>{label}</span>{consequence && <small>{consequence}</small>}</button>
    {error && <span className="ask-action-error" role="alert">{error}</span>}
  </span>;
}
