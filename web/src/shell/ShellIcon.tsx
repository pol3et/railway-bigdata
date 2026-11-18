import React from 'react';
const paths = {
  sidebar: <><rect x="2.5" y="3" width="15" height="14" rx="2"/><path d="M7 3v14"/></>,
  plus: <path d="M10 4v12M4 10h12"/>,
  search: <><circle cx="8.5" cy="8.5" r="5"/><path d="m12 12 5 5"/></>,
  trash: <><path d="M3 5h14M7 5V3h6v2M5 5l1 12h8l1-12M8 8v6m4-6v6"/></>,
  settings: <><path d="m8 3 1-1h2l1 1 1 2 2 1 2 1v4l-2 1-2 1-1 3H8l-1-3-2-1-2-1V7l2-1 2-1Z"/><circle cx="10" cy="9" r="2.5"/></>,
  more: <><circle cx="4" cy="10" r=".8"/><circle cx="10" cy="10" r=".8"/><circle cx="16" cy="10" r=".8"/></>,
  chat: <path d="M3 3h14v11H8l-5 3Z"/>,
};
export function ShellIcon({ name }: { name: keyof typeof paths }) {
  return <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>;
}
