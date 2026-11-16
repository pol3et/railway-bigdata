import React from 'react';
import { StreamProvider } from '../src/stream/Provider';
import '../src/design/tokens.css';
import '../src/design/components.css';
import '../src/design/shell.css';
import '../src/widgets/widgets.css';
// The grid's base rules and motion live in src/design/board.css. The library
// stylesheets are not imported: they transition width and height on every item.
import '../src/design/board.css';

export const metadata = { title: 'Railway · Evidence workspace', description: 'Railway questions with their sources.' };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return <html lang="en"><body><StreamProvider>{children}</StreamProvider></body></html>;
}
