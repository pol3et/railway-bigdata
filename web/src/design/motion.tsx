'use client';
import {createContext} from 'react';

export type Arrival = {widgetId: string; live: boolean};
export const ArrivalContext = createContext<Arrival | null>(null);

// One browser document is one session. SSR and other documents never share identities.
const consumed = new WeakMap<Document, Map<string, Set<string>>>();
export function consumeArrival(document: Document, moment: string, id: string, live: boolean) {
  let moments = consumed.get(document);
  if (!moments) consumed.set(document, moments = new Map());
  let ids = moments.get(moment);
  if (!ids) moments.set(moment, ids = new Set());
  const seen = ids.has(id); ids.add(id);
  return live && !seen;
}

export function reducedMotion(document: Document) {
  return document.documentElement.dataset.reduceMotion === 'true'
    || !!document.defaultView?.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
}
export function watchMotion(document: Document, changed: () => void) {
  const query = document.defaultView?.matchMedia?.('(prefers-reduced-motion: reduce)');
  query?.addEventListener?.('change', changed);
  const observer = new (document.defaultView!.MutationObserver)(changed);
  observer.observe(document.documentElement, {attributes:true, attributeFilter:['data-reduce-motion']});
  return () => {query?.removeEventListener?.('change', changed); observer.disconnect();};
}
/** Parse CSS time units here, outside the data renderer's numeric boundary. */
export function motionMilliseconds(element: Element, token: `--motion-${string}`) {
  const value = element.ownerDocument.defaultView!.getComputedStyle(element).getPropertyValue(token).trim();
  if (value.endsWith('ms')) return Number(value.slice(0,-2));
  if (value.endsWith('s')) return Number(value.slice(0,-1)) * 1000;
  return NaN;
}
