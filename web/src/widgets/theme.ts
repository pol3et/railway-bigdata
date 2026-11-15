import type { ViewThemeTokens } from '../generated/contracts';

// Resolve U's live CSS tokens. Fallbacks match U for server-side rendering.
export const defaultTokens: ViewThemeTokens = {surface: '#fcfcfb', ink: '#0b0b0b', ink_2: '#52514e',
  hairline: 'rgba(11, 11, 11, .10)', missing: '#c3c2b7', critical: '#d03b3b', accent: '#2a5bd7',
  series_1: '#2a78d6', series_2: '#eb6834', series_3: '#1baf7a', series_4: '#eda100',
  series_5: '#e87ba4', series_6: '#008300', series_7: '#6250d6', series_8: '#e34948',
  font_ui: 'system-ui, -apple-system, "Segoe UI", sans-serif'};
export function themeTokens(element?: Element): ViewThemeTokens {
  if (!element || typeof getComputedStyle === 'undefined') return defaultTokens;
  const style = getComputedStyle(element);
  return Object.fromEntries(Object.entries(defaultTokens).map(([key, value]) =>
    [key, style.getPropertyValue('--' + key.replaceAll('_', '-')).trim() || value]));
}
