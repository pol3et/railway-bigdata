'use client';
import React, { useEffect, useRef } from 'react';

export const CHAT_WIDTH = { default: 400, min: 320, max: 720, step: 16, boardMin: 480, storageKey: 'railway.chatWidth' };

/** Clamp to the panel limits and leave the board at least its minimum width. */
export function clampChatWidth(width: number, shellWidth?: number) {
  const room = shellWidth ? shellWidth - 56 - CHAT_WIDTH.boardMin : CHAT_WIDTH.max;
  const max = Math.max(CHAT_WIDTH.min, Math.min(CHAT_WIDTH.max, room));
  return Math.round(Math.min(max, Math.max(CHAT_WIDTH.min, Number.isFinite(width) ? width : CHAT_WIDTH.default)));
}
export function readChatWidth(): number | null {
  try {
    const raw = window.localStorage.getItem(CHAT_WIDTH.storageKey);
    const value = raw === null ? NaN : Number(raw);
    return Number.isFinite(value) ? clampChatWidth(value) : null;
  } catch { return null; }
}
export function storeChatWidth(width: number) {
  try { window.localStorage.setItem(CHAT_WIDTH.storageKey, String(width)); } catch { /* private mode or quota: keep the in-memory width */ }
}

/**
 * Boundary between board and conversation. Pointer moves write the width straight to a CSS
 * variable, at most once per animation frame, and React state is committed on release.
 * Keyboard: arrows move 16 px (Shift: 64 px), Home/End go to the limits; double-click resets.
 */
export function PanelResizer({ width, onChange, shell, controls }: { width: number; onChange: (width: number) => void;
  shell: React.RefObject<HTMLElement | null>; controls: string }) {
  const drag = useRef<{ pointer: number; pending: number; frame: number } | null>(null);
  useEffect(() => () => { if (drag.current?.frame) cancelAnimationFrame(drag.current.frame); }, []);
  const shellWidth = () => shell.current?.getBoundingClientRect().width;
  const paint = (value: number) => shell.current?.style.setProperty('--chat-width', `${value}px`);
  const commit = (value: number) => { const next = clampChatWidth(value, shellWidth()); paint(next); onChange(next); };
  const max = clampChatWidth(CHAT_WIDTH.max, shellWidth());
  return <div className="panel-resizer" role="separator" aria-orientation="vertical" tabIndex={0}
    aria-label="Resize conversation panel" aria-controls={controls}
    aria-valuemin={CHAT_WIDTH.min} aria-valuemax={max} aria-valuenow={width}
    title="Drag to resize the conversation · double-click to reset"
    onPointerDown={event => {
      if (event.button !== 0) return;
      event.preventDefault();
      event.currentTarget.setPointerCapture(event.pointerId);
      drag.current = { pointer: event.pointerId, pending: width, frame: 0 };
      shell.current?.setAttribute('data-panel-resizing', '');
    }}
    onPointerMove={event => {
      const state = drag.current, box = shell.current?.getBoundingClientRect();
      if (!state || state.pointer !== event.pointerId || !box) return;
      state.pending = clampChatWidth(box.right - event.clientX, box.width);
      if (!state.frame) state.frame = requestAnimationFrame(() => { state.frame = 0; paint(state.pending); });
    }}
    onPointerUp={event => {
      const state = drag.current;
      if (!state || state.pointer !== event.pointerId) return;
      if (state.frame) cancelAnimationFrame(state.frame);
      drag.current = null;
      shell.current?.removeAttribute('data-panel-resizing');
      commit(state.pending);
    }}
    onPointerCancel={() => {
      if (drag.current?.frame) cancelAnimationFrame(drag.current.frame);
      drag.current = null;
      shell.current?.removeAttribute('data-panel-resizing');
      paint(width);
    }}
    onDoubleClick={() => commit(CHAT_WIDTH.default)}
    onKeyDown={event => {
      const step = event.shiftKey ? CHAT_WIDTH.step * 4 : CHAT_WIDTH.step;
      const next = ({ ArrowLeft: width + step, ArrowRight: width - step, Home: CHAT_WIDTH.min, End: CHAT_WIDTH.max } as Record<string, number>)[event.key];
      if (next === undefined) return;
      event.preventDefault();
      commit(next);
    }}><span aria-hidden="true" /></div>;
}
