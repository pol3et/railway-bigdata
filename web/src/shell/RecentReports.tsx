'use client';
import React from 'react';
import { useReportList } from './useReports';
import { ReportRow } from './Sidebar';
export function RecentReports() {
  const reports = useReportList();
  if (!reports?.activeItems.length) return null;
  return <section className="recent-reports" aria-label="Recent reports"><h2>Recent reports</h2>
    <ul>{reports.activeItems.slice(0, 5).map(item => <ReportRow key={item.report_id} item={item} current={false} />)}</ul>
  </section>;
}
