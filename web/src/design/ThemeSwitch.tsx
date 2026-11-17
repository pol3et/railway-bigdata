'use client';
import React, { useId } from 'react';
import { useTheme } from './useTheme';
import type { Theme } from './theme-store';

const choices: { value: Theme; label: string; icon: React.ReactNode }[] = [
  { value: 'system', label: 'System', icon: <><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8m-4-4v4"/></> },
  { value: 'light', label: 'Light', icon: <><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/></> },
  { value: 'dark', label: 'Dark', icon: <path d="M20 14a8 8 0 0 1-10-10 8.5 8.5 0 1 0 10 10Z"/> },
];

export function ThemeSwitch() {
  const { theme, setTheme } = useTheme();
  const name = useId();
  return <div className="theme-switch" role="group" aria-label="Colour theme">
    {choices.map(({ value, label, icon }) => <label key={value} className="theme-choice" title={`${label} theme`}>
      <input type="radio" name={name} value={value} checked={theme === value} aria-label={`${label} theme`}
        onChange={() => setTheme(value)}/>
      <span className="theme-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">{icon}</svg></span>
      <span className="theme-tooltip" aria-hidden="true">{label}</span>
    </label>)}
  </div>;
}
