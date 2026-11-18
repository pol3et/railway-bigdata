'use client';
import { useCallback, useLayoutEffect, useState } from 'react';

export type PanelPreference = { width: number; collapsed: boolean };
export const SIDEBAR_WIDTH = { default: 264, min: 200, max: 360, collapsed: 56 };
export function usePanelPreference(key: 'railway.sidebar' | 'railway.chat', limits: { default: number; min: number; max: number }) {
  const [value, setValue] = useState<PanelPreference>({ width: limits.default, collapsed: false });
  useLayoutEffect(() => {
    let fallback = { width: key === 'railway.chat' && window.innerWidth < 1280 ? 360 : limits.default,
      collapsed: key === 'railway.sidebar' ? window.innerWidth < 1280 : window.innerWidth < 1024 };
    try {
      const saved: unknown = JSON.parse(window.localStorage.getItem(key) ?? 'null');
      if (saved && typeof saved === 'object' && 'width' in saved && 'collapsed' in saved
        && typeof saved.width === 'number' && Number.isFinite(saved.width) && typeof saved.collapsed === 'boolean') {
        fallback = { width: Math.round(Math.max(limits.min, Math.min(limits.max, saved.width))), collapsed: saved.collapsed };
      }
    } catch { /* Storage is optional; layout remains usable in this tab. */ }
    setValue(fallback);
  }, [key, limits.default, limits.min, limits.max]);
  const update = useCallback((change: Partial<PanelPreference> | ((previous: PanelPreference) => PanelPreference)) => {
    setValue(previous => {
      const next = typeof change === 'function' ? change(previous) : { ...previous, ...change };
      next.width = Math.round(Math.max(limits.min, Math.min(limits.max, next.width)));
      try { window.localStorage.setItem(key, JSON.stringify(next)); } catch { /* Keep in-memory preference. */ }
      return next;
    });
  }, [key, limits.min, limits.max]);
  return [value, update] as const;
}

export function isTextEntry(target: EventTarget | null) {
  return target instanceof HTMLElement && !!target.closest('input, textarea, select, [contenteditable="true"], [role="textbox"]');
}
