import React from 'react';
import { WorkspaceRoute } from '../../../src/board/WorkspaceProvider';

export default async function Page({ params }: { params: Promise<{ reportId: string }> }) {
  const { reportId } = await params;
  return <WorkspaceRoute reportId={reportId} />;
}
