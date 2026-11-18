'use client';
import { createContext, useContext, useRef, useState } from 'react';
import { useInfiniteQuery, useQueryClient, type InfiniteData } from '@tanstack/react-query';
import { ReportError, reportRepository } from '../reports/repository';
import type { ReportList, ReportListItem } from '../generated/contracts';

export type ReportsRepository = ReturnType<typeof reportRepository>;
const listKey = ['reports', 'list'] as const;
export function useReports(repository: ReportsRepository) {
  const client = useQueryClient();
  const [view, setView] = useState<'active' | 'trashed'>('active');
  const query = (status: 'active' | 'trashed', enabled = true) => ({
    queryKey: [...listKey, status], initialPageParam: null as string | null,
    queryFn: ({ pageParam }: { pageParam: string | null }) => repository.list({ status, cursor: pageParam }),
    getNextPageParam: (page: ReportList) => page.next_cursor,
    enabled, retry: false, staleTime: 15_000, refetchInterval: 30_000,
  });
  const active = useInfiniteQuery(query('active'));
  const trashed = useInfiniteQuery(query('trashed', view === 'trashed'));
  const entries = (data?: InfiniteData<ReportList>) => Array.from(new Map(data?.pages.flatMap(p => p.items).map(item => [item.report_id, item]) ?? []).values());
  const activeItems = entries(active.data), trashedItems = entries(trashed.data);
  const ids = useRef(new Map<string, string>());
  const refresh = () => client.invalidateQueries({ queryKey: listKey });
  async function mutate(operation: 'rename' | 'trash' | 'restoreFromTrash', item: Pick<ReportListItem, 'report_id' | 'report_version'>, title?: string) {
    const payload = { expected_head: item.report_version, ...(title === undefined ? {} : { title }) };
    const key = JSON.stringify([operation, item.report_id, payload]);
    const client_request_id = ids.current.get(key) ?? crypto.randomUUID();
    ids.current.set(key, client_request_id);
    try {
      if (operation === 'rename') {
        const result = await repository.rename(item.report_id, { ...payload, title: title!, client_request_id });
        client.setQueriesData<InfiniteData<ReportList>>({ queryKey: listKey }, old => old && ({ ...old,
          pages: old.pages.map(p => ({ ...p, items: p.items.map(row => row.report_id === result.report_id
            ? { ...row, title: result.title, report_version: result.report_version } : row) })) }));
      } else {
        await repository[operation](item.report_id, { expected_head: item.report_version, client_request_id });
        const from = operation === 'trash' ? 'active' : 'trashed';
        client.setQueryData<InfiniteData<ReportList>>([...listKey, from], old => old && ({ ...old,
          pages: old.pages.map(p => ({ ...p, items: p.items.filter(row => row.report_id !== item.report_id) })) }));
      }
      ids.current.delete(key);
      void refresh();
    } catch (error) {
      // A rejected version needs a refreshed head and a new request; uncertain network failures replay the receipt.
      if (error instanceof ReportError && error.status === 409) { ids.current.delete(key); void refresh(); }
      throw error;
    }
  }
  return { view, setView, activeItems, trashedItems, list: view === 'active' ? active : trashed, refresh,
    rename: (item: Pick<ReportListItem, 'report_id' | 'report_version'>, title: string) => mutate('rename', item, title),
    trash: (item: Pick<ReportListItem, 'report_id' | 'report_version'>) => mutate('trash', item),
    restore: (item: Pick<ReportListItem, 'report_id' | 'report_version'>) => mutate('restoreFromTrash', item) };
}
export type ReportsState = ReturnType<typeof useReports>;
export const ReportsContext = createContext<ReportsState | null>(null);
export const useReportList = () => useContext(ReportsContext);

export function mutationError(error: unknown, fallback: string) {
  return error instanceof ReportError && error.status === 409
    ? 'This report changed in another tab. The list has been refreshed; review your draft and try again.' : fallback;
}
