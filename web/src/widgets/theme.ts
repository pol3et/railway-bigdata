import type { ViewThemeTokens } from '../generated/contracts';

// Resolve U's live CSS tokens. Fallbacks match U for server-side rendering.
export const defaultTokens: ViewThemeTokens = {surface: '#fcfcfb', ink: '#0b0b0b', ink_2: '#52514e',
  hairline: 'rgba(11, 11, 11, .10)', missing: '#c3c2b7', critical: '#c23333', accent: '#2a5bd7',
  // Browser colours always come from --series-1…8, in brand order. A non-DOM
  // render uses neutral ink rather than maintaining a second, stale palette.
  series_1: 'currentColor', series_2: 'currentColor', series_3: 'currentColor', series_4: 'currentColor',
  series_5: 'currentColor', series_6: 'currentColor', series_7: 'currentColor', series_8: 'currentColor',
  font_ui: 'system-ui, -apple-system, "Segoe UI", sans-serif'};
export function themeTokens(element?: Element): ViewThemeTokens {
  if (!element || typeof getComputedStyle === 'undefined') return defaultTokens;
  const style = getComputedStyle(element);
  // Custom properties retain light-dark()/color-mix() syntax. Vega needs concrete
  // colours, so resolve them through a real CSS colour property in the same scope.
  const probe = element.ownerDocument.createElement('span');
  probe.hidden = true;
  element.append(probe);
  try {
    return Object.fromEntries(Object.entries(defaultTokens).map(([key, fallback]) => {
      const value = style.getPropertyValue('--' + key.replaceAll('_', '-')).trim();
      if (!value || key === 'font_ui') return [key, value || fallback];
      probe.style.color = '';
      probe.style.color = value;
      return [key, probe.style.color ? getComputedStyle(probe).color : fallback];
    }));
  } finally { probe.remove(); }
}
