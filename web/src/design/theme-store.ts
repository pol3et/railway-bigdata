export type Theme = 'system' | 'light' | 'dark';
export const THEME_STORAGE_KEY = 'railway.theme';
const validTheme = (value: unknown): Theme => value === 'light' || value === 'dark' ? value : 'system';

// Runs synchronously in the document head, before CSS/body paint or React hydration.
export const THEME_BOOTSTRAP = `(()=>{let t;try{t=localStorage.getItem('${THEME_STORAGE_KEY}')}catch{}if(t==='light'||t==='dark')document.documentElement.setAttribute('data-theme',t);else document.documentElement.removeAttribute('data-theme')})();`;

export function createThemeStore(browser?: Window) {
  const read = (): Theme => {
    try { return validTheme(browser?.localStorage.getItem(THEME_STORAGE_KEY)); }
    catch { return 'system'; }
  };
  let theme = read();
  const media = browser?.matchMedia?.('(prefers-color-scheme: dark)');
  const listeners = new Set<() => void>();
  const notify = () => listeners.forEach(listener => listener());
  const apply = () => {
    const root = browser?.document.documentElement;
    if (theme === 'system') root?.removeAttribute('data-theme');
    else root?.setAttribute('data-theme', theme);
  };
  const storageChanged = (event: StorageEvent) => {
    if (event.key !== null && event.key !== THEME_STORAGE_KEY) return;
    theme = read(); apply(); notify();
  };
  apply();
  return {
    getSnapshot: () => theme,
    getResolvedSnapshot: (): 'light' | 'dark' => theme === 'system' ? media?.matches ? 'dark' : 'light' : theme,
    subscribe(listener: () => void) {
      if (!listeners.size) {
        browser?.addEventListener('storage', storageChanged);
        media?.addEventListener('change', notify);
      }
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
        if (!listeners.size) {
          browser?.removeEventListener('storage', storageChanged);
          media?.removeEventListener('change', notify);
        }
      };
    },
    setTheme(value: Theme) {
      theme = validTheme(value);
      apply();
      try {
        if (theme === 'system') browser?.localStorage.removeItem(THEME_STORAGE_KEY);
        else browser?.localStorage.setItem(THEME_STORAGE_KEY, theme);
      } catch { /* The choice still works for this tab when storage is blocked/full. */ }
      notify();
    },
  };
}

const stores = new WeakMap<Window, ReturnType<typeof createThemeStore>>();
const serverStore = createThemeStore();
export function getThemeStore() {
  if (typeof window === 'undefined') return serverStore;
  let store = stores.get(window);
  if (!store) { store = createThemeStore(window); stores.set(window, store); }
  return store;
}
