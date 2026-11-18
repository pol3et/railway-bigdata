import type { LayoutItem, WidgetPart } from './types';

export function constrain(item: LayoutItem, widget?: WidgetPart): LayoutItem {
  const hints = widget?.layoutHints;
  const preset = widget?.spec?.view.preset;
  const minRows = preset === 'line' || preset === 'bar' ? 5 : preset === 'key_number' ? 2 : preset === 'table' || preset === 'source_comparison' ? 4 : 1;
  const integer = (n: number, fallback: number) => Number.isFinite(n) ? Math.round(n) : fallback;
  const width = Math.min(12, Math.max(hints?.minCols ?? 1, integer(item.width, 6)));
  return { item_id: item.item_id, widget_version: widget?.version ?? item.widget_version,
    col: Math.max(0, Math.min(12 - width, integer(item.col, 0))),
    row: Math.max(0, integer(item.row, 0)), width,
    height: Math.max(minRows, hints?.minRows ?? 1, integer(item.height, 4)), breakpoint: 'desktop' };
}

export function appendItem(layout: LayoutItem[], widget: WidgetPart): LayoutItem {
  const chart=widget.spec?.view.preset==='line'||widget.spec?.view.preset==='bar';
  const item = constrain({ item_id: widget.widgetId, widget_version: widget.version,
    col: 0, row: 0, width: layout.length ? widget.layoutHints.prefCols : 12,
    // Six rows leave room for axes, caption and provenance at the default size;
    // a person can still resize a chart down to the five-row minimum.
    height: Math.max(widget.layoutHints.prefRows,chart?6:1), breakpoint: 'desktop' }, widget);
  const last = [...layout].sort((a, b) => a.row - b.row || a.col - b.col).at(-1);
  if (!last) return item;
  if (last.col + last.width + item.width <= 12) {
    return { ...item, col: last.col + last.width, row: last.row };
  }
  return { ...item, row: Math.max(...layout.map(i => i.row + i.height)) };
}

export function isLayout(value: unknown): value is LayoutItem[] {
  return Array.isArray(value) && value.every(item => item && typeof item.item_id === 'string'
    && ['widget_version', 'col', 'row', 'width', 'height'].every(key =>
      typeof item[key] === 'number' && Number.isFinite(item[key])));
}
