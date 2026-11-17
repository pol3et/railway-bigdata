import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';
import { JSDOM } from 'jsdom';
import { createThemeStore, THEME_BOOTSTRAP, THEME_STORAGE_KEY } from '../../design/theme-store';

function browser(stored?: string) {
  const dom = new JSDOM('<!doctype html><html></html>', { url: 'https://theme.test', runScripts: 'dangerously' });
  const window = dom.window as unknown as Window;
  if (stored !== undefined) window.localStorage.setItem(THEME_STORAGE_KEY, stored);
  return { dom, window };
}

test('theme defaults to system with no explicit root override', () => {
  const { dom, window } = browser();
  window.document.documentElement.dataset.theme = 'dark';
  const store = createThemeStore(window);
  assert.equal(store.getSnapshot(), 'system');
  assert.equal(store.getResolvedSnapshot(), 'light');
  assert.equal(window.document.documentElement.hasAttribute('data-theme'), false);
  dom.window.close();
});

test('light and dark persist across store recreation; system removes the override', () => {
  const { dom, window } = browser();
  const store = createThemeStore(window);
  for (const theme of ['light', 'dark'] as const) {
    store.setTheme(theme);
    assert.equal(window.localStorage.getItem(THEME_STORAGE_KEY), theme);
    assert.equal(window.document.documentElement.dataset.theme, theme);
    assert.equal(createThemeStore(window).getSnapshot(), theme);
  }
  store.setTheme('system');
  assert.equal(window.localStorage.getItem(THEME_STORAGE_KEY), null);
  assert.equal(window.document.documentElement.hasAttribute('data-theme'), false);
  assert.equal(createThemeStore(window).getSnapshot(), 'system');
  dom.window.close();
});

test('invalid stored values fall back to system', () => {
  for (const value of ['sepia', 'DARK', '', 'null', '{"theme":"dark"}']) {
    const { dom, window } = browser(value);
    assert.equal(createThemeStore(window).getSnapshot(), 'system');
    assert.equal(window.document.documentElement.hasAttribute('data-theme'), false);
    dom.window.close();
  }
});

test('blocked storage still allows local switching', () => {
  const { dom, window } = browser();
  Object.defineProperty(window, 'localStorage', { get() { throw new Error('SecurityError'); } });
  const store = createThemeStore(window);
  assert.equal(store.getSnapshot(), 'system');
  store.setTheme('dark');
  assert.equal(store.getResolvedSnapshot(), 'dark');
  assert.equal(window.document.documentElement.dataset.theme, 'dark');
  store.setTheme('system');
  assert.equal(window.document.documentElement.hasAttribute('data-theme'), false);
  dom.window.close();
});

test('full storage does not prevent the current tab from changing theme', () => {
  const { dom, window } = browser('light');
  Object.defineProperty(window, 'localStorage', { value: { getItem: () => 'light', setItem() { throw new Error('QuotaExceededError'); }, removeItem() { throw new Error('SecurityError'); } } });
  const store = createThemeStore(window);
  store.setTheme('dark');
  assert.equal(store.getSnapshot(), 'dark');
  assert.equal(window.document.documentElement.dataset.theme, 'dark');
  store.setTheme('system');
  assert.equal(window.document.documentElement.hasAttribute('data-theme'), false);
  dom.window.close();
});

test('system follows media changes while explicit themes stay fixed; subscriptions clean up', () => {
  const { dom, window } = browser();
  const media = new dom.window.EventTarget() as EventTarget & { matches: boolean };
  media.matches = true;
  window.matchMedia = () => media as MediaQueryList;
  const store = createThemeStore(window);
  let changes = 0;
  const stop = store.subscribe(() => changes++);
  assert.equal(store.getResolvedSnapshot(), 'dark');
  media.matches = false; media.dispatchEvent(new dom.window.Event('change'));
  assert.equal(changes, 1);
  assert.equal(store.getResolvedSnapshot(), 'light');
  store.setTheme('dark');
  media.dispatchEvent(new dom.window.Event('change'));
  assert.equal(store.getResolvedSnapshot(), 'dark');
  const before = changes; stop(); media.dispatchEvent(new dom.window.Event('change'));
  assert.equal(changes, before);
  dom.window.close();
});

test('another tab can update or clear the stored preference', () => {
  const { dom, window } = browser('light');
  const store = createThemeStore(window);
  let changes = 0;
  const stop = store.subscribe(() => changes++);
  window.localStorage.setItem(THEME_STORAGE_KEY, 'dark');
  window.dispatchEvent(new dom.window.StorageEvent('storage', { key: THEME_STORAGE_KEY }));
  assert.equal(store.getSnapshot(), 'dark');
  assert.equal(window.document.documentElement.dataset.theme, 'dark');
  window.localStorage.clear();
  window.dispatchEvent(new dom.window.StorageEvent('storage', { key: null }));
  assert.equal(store.getSnapshot(), 'system');
  assert.equal(window.document.documentElement.hasAttribute('data-theme'), false);
  assert.equal(changes, 2);
  stop(); dom.window.close();
});

test('head bootstrap applies stored choice before body parsing without React', () => {
  for (const stored of [null, 'light', 'dark', 'invalid', 'blocked']) {
    const dom = new JSDOM(`<!doctype html><html><head><script>${THEME_BOOTSTRAP}</script><script>window.beforeBody = [document.body, document.documentElement.getAttribute('data-theme')]</script></head><body></body></html>`, {
      url: 'https://theme.test', runScripts: 'dangerously', beforeParse(window) {
        if (stored === 'blocked') Object.defineProperty(window, 'localStorage', { get() { throw new Error('SecurityError'); } });
        else if (stored) window.localStorage.setItem(THEME_STORAGE_KEY, stored);
      },
    });
    assert.equal(dom.window.beforeBody[0], null);
    assert.equal(dom.window.beforeBody[1], stored === 'light' || stored === 'dark' ? stored : null);
    dom.window.close();
  }
  const layout = readFileSync(new URL('../../../app/layout.tsx', import.meta.url), 'utf8');
  assert.match(layout, /<head><script dangerouslySetInnerHTML=\{\{ __html: THEME_BOOTSTRAP \}\}\/\><\/head><body>/);
});
