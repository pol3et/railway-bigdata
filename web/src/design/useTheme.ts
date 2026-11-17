'use client';
import { useSyncExternalStore } from 'react';
import { getThemeStore, type Theme } from './theme-store';

export function useTheme() {
  const store = getThemeStore();
  const theme = useSyncExternalStore(store.subscribe, store.getSnapshot, (): Theme => 'system');
  return { theme, setTheme: store.setTheme };
}

export function useResolvedTheme() {
  const store = getThemeStore();
  return useSyncExternalStore(store.subscribe, store.getResolvedSnapshot, () => 'light' as const);
}
