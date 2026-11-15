import type { ExecutionRow, Selection, SelectionKind, SelectionMarkKey } from '../generated/contracts';

export function selectionFor(row: ExecutionRow, kind: SelectionKind, column: string | null): Selection {
  const v = row.values;
  if (typeof v._vw_widget_id !== 'string' || typeof v._vw_version !== 'number' ||
      typeof v._vw_render_hash !== 'string' || !/^[a-f0-9]{64}$/.test(v._vw_render_hash) ||
      typeof v._vw_row_id !== 'string') throw new Error('Unbound render row');
  return {kind, widget_id: v._vw_widget_id, version: v._vw_version, render_hash: v._vw_render_hash,
    row_ids: [v._vw_row_id], keys: Object.fromEntries(Object.entries(v).filter(([k, value]) =>
      !k.startsWith('_vw_') && !(k in row.cells) && typeof value === 'string')) as Record<string, string>,
    column, range: null, passage_id: null, char_span: null};
}

export function markFor(row: ExecutionRow, layerId: string, column: string | null): SelectionMarkKey {
  const selection = selectionFor(row, 'cell', column);
  return {widget_id: selection.widget_id, version: selection.version, row_id: selection.row_ids[0],
    layer_id: layerId, column};
}
