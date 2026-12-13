import React from 'react';
import { StreamProvider } from '../src/stream/Provider';
import { AppShell } from '../src/shell/AppShell';
import { THEME_BOOTSTRAP } from '../src/design/theme-store';
import '../src/design/tokens.css';
import '../src/design/theme.css';
import '../src/design/components.css';
import '../src/design/shell.css';
import '../src/widgets/widgets.css';
// The grid's base rules and motion live in src/design/board.css. The library
// stylesheets are not imported: they transition width and height on every item.
import '../src/design/board.css';
import '../src/conversation/work.css';
import '../src/conversation/approvals.css';
import '../src/design/chips.css';
import '../src/board/tile.css';
import '../src/design/brand.css';
import '../src/design/working-line.css';
import '../src/board/history.css';
import '../src/design/toast.css';
import '../src/shell/sidebar.css';
import '../src/shell/report-header.css';
import '../src/design/motion-states.css';
import '../src/evidence/evidence-panel.css';
import '../src/shell/shortcuts.css';
import '../src/board/keyboard-layout.css';

export const metadata = { title: 'Railway · Evidence workspace', description: 'Railway questions with their sources.' };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return <html lang="en" suppressHydrationWarning><head><script dangerouslySetInnerHTML={{ __html: THEME_BOOTSTRAP }}/></head><body><StreamProvider><AppShell>{children}</AppShell></StreamProvider></body></html>;
}
