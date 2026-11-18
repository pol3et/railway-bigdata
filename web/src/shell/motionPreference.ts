'use client';
import { useLayoutEffect, useState } from 'react';

export function useMotionPreference() {
  const [motion, setMotion] = useState('system');
  useLayoutEffect(() => {
    try { if (window.localStorage.getItem('railway.motion') === 'reduce') {
      setMotion('reduce'); document.documentElement.setAttribute('data-reduce-motion', 'true');
    } } catch { /* System preference still applies through CSS. */ }
  }, []);
  function update(value: string) {
    const next = value === 'reduce' ? 'reduce' : 'system';
    setMotion(next);
    if (next === 'reduce') document.documentElement.setAttribute('data-reduce-motion', 'true');
    else document.documentElement.removeAttribute('data-reduce-motion');
    try { window.localStorage.setItem('railway.motion', next); } catch { /* Keep this tab's choice. */ }
  }
  return { motion, update };
}
