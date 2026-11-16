import React from 'react';
import { StreamProvider } from '../src/stream/Provider';
import '../src/design/tokens.css';
import '../src/design/shell.css';
import '../src/widgets/widgets.css';
import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';

export const metadata = { title: 'Railway · Evidence workspace', description: 'Railway questions with their sources.' };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return <html lang="en"><body><StreamProvider>{children}</StreamProvider></body></html>;
}
