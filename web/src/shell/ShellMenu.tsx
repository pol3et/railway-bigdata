'use client';
import React, { useEffect, useId, useRef, useState } from 'react';

export function ShellMenu({ label, icon, children, dialog = false }: {
  label: string; icon: React.ReactNode; children: React.ReactNode; dialog?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null), trigger = useRef<HTMLButtonElement>(null), id = useId();
  const close = () => { setOpen(false); trigger.current?.focus(); };
  useEffect(() => {
    if (!open) return;
    root.current?.querySelector<HTMLElement>('.shell-menu-panel button, .shell-menu-panel input')?.focus();
    const outside = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  return <div className="shell-menu" ref={root} onKeyDown={event => {
    if (event.key === 'Escape' && open) { event.stopPropagation(); close(); }
    if (!open || dialog) return;
    const items = Array.from(root.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? []);
    const current = items.indexOf(document.activeElement as HTMLButtonElement);
    const index = event.key === 'ArrowDown' ? (current + 1) % items.length : event.key === 'ArrowUp'
      ? (current - 1 + items.length) % items.length : event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : undefined;
    if (index !== undefined) { event.preventDefault(); items[index]?.focus(); }
  }}>
    <button ref={trigger} type="button" className="shell-icon-button" aria-label={label} title={label}
      aria-haspopup={dialog ? 'dialog' : 'menu'} aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>{icon}</button>
    {open && <div className="shell-menu-panel" id={id} role={dialog ? 'dialog' : 'menu'} aria-label={label}
      onClick={e => { if (!dialog && (e.target as HTMLElement).closest('[role="menuitem"]')) setOpen(false); }}>{children}</div>}
  </div>;
}
