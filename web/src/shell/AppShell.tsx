'use client';
import React from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { AppShellFrame } from './AppShellFrame';

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname(), router = useRouter();
  return <AppShellFrame pathname={pathname} navigate={path => router.push(path)}>{children}</AppShellFrame>;
}
