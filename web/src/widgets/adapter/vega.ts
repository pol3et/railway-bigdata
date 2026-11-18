import type { TopLevelSpec } from 'vega-lite';
import type { View } from 'vega';
import type { ExecutionRow, SelectionMarkKey, ViewIR, ViewPixelSize, ViewRenderTables, ViewThemeTokens } from '../../generated/contracts';
import { defaultTokens } from '../theme';
import { markers } from '../markers';
import { placeLabel, sentenceCase, unitCodeFor, unitLabel } from '../format';
import { consumeArrival, motionMilliseconds, reducedMotion, watchMotion, type Arrival } from '../../design/motion';

type Layer = ViewIR['layers'][number];
type Channel = Layer['encoding']['x'];
type Draft = {row: ExecutionRow; layerId: string; column: string | null};
export type ChartHandle = {view: View; container: HTMLElement; listeners: Set<(draft: Draft) => void>; dispose: () => void;
  tokens: ViewThemeTokens; prefix: string; bound: WeakSet<Element>; size: ViewPixelSize;
  resizing?: Promise<void>; next?: ViewPixelSize; disposed?: boolean; stopArrival?: () => void;
  gapRows?: ExecutionRow[]; series?: string[]};
// Library-specific options and SVG scene-item access are confined to this adapter.
type Options = Record<string, any>;

export const supports = () => ({marks: ['point', 'line', 'bar', 'rect', 'rule', 'text', 'tick'],
  coordinates: ['cartesian'], channels: ['x', 'x2', 'y', 'y2', 'color', 'fill', 'opacity', 'stroke_dash', 'detail', 'order', 'key', 'tooltip', 'text']});

function channel(c: Channel, tokens: ViewThemeTokens): Options | undefined {
  if (!c) return undefined;
  if ('field' in c) {
    const result: Options = {field: c.field, ...(c.type ? {type: c.type === 'geo_key' ? 'nominal' : c.type} : {})};
    if (c.map) result.scale = {domain: Object.keys(c.map).map(placeLabel), range: Object.values(c.map).map(v =>
      v === 'solid' ? [1, 0] : v === 'dashed' ? [6, 4] : v === 'dotted' ? [2, 3] : v.startsWith('token:') ? tokens[v.slice(6)] : v)};
    return result;
  }
  if ('value' in c) return {value: tokens[c.value.slice(6)]};
  return {datum: typeof c.datum === 'string' ? Number(c.datum) : c.datum};
}

function rowsFor(layer: Layer, tables: ViewRenderTables): Options[] {
  return tables[layer.data].filter(row => !layer.annotation_id || row.row_id === layer.annotation_id).map(row => {
    const values: Options = {...row.values, _vw_source_row: row, _vw_layer: layer.id};
    // Format display fields in the adapter copy only. Selection/citation identity stays raw.
    for (const [field, value] of Object.entries(row.values)) {
      if (typeof value === 'string' && (!field.startsWith('_vw_') ||
          ['_vw_x', '_vw_series', '_vw_label', '_vw_subject', '_vw_series_label'].includes(field))) {
        values[field] = placeLabel(value);
      }
    }
    for (const c of Object.values(layer.encoding)) {
      if (c && !Array.isArray(c) && 'field' in c && 'type' in c && c.type === 'quantitative') {
        const value = values[c.field];
        if (value === null || value === undefined) values[c.field] = null;
        else {
          const position = Number(value); // Decimal-to-pixel boundary only. Exact text stays in _vw_display.
          if (!Number.isFinite(position)) throw new Error('UNSUPPORTED_VALUE: chart position is not finite');
          values[c.field] = position;
        }
      }
    }
    return values;
  });
}

export function specification(ir: ViewIR, tables: ViewRenderTables, supplied: ViewThemeTokens, size: ViewPixelSize): Options {
  if (ir.ir_version !== 1 || ir.coordinate !== 'cartesian') throw new Error('UNSUPPORTED_MARK: coordinate or IR version');
  const tokens = {...defaultTokens, ...supplied};
  const layers: Options[] = [];
  const lineEnds=new Map<string,{row:Options;encoding:Options}>();
  const labelEnds=(ir.scales.color?.domain?.length??0)>=4;
  const groupedBars = ir.layers.some(layer => layer.mark === 'bar') && (ir.scales.color?.domain?.length ?? 0) > 1
    && tables.main.some(row => row.values._vw_x !== row.values._vw_series);
  for (const layer of ir.layers) {
    if (!supports().marks.includes(layer.mark)) throw new Error('UNSUPPORTED_MARK: ' + layer.mark);
    const rows = rowsFor(layer, tables);
    const encoding: Options = {};
    for (const [name, value] of Object.entries(layer.encoding)) {
      if (name === 'key' || name === 'href' || !value) continue;
      if (name === 'tooltip') {encoding.tooltip = layer.encoding.tooltip.map(field => ({field, type: 'nominal', title: field.replace('_vw_', '')})); continue;}
      encoding[name === 'stroke_dash' ? 'strokeDash' : name] = channel(value as Channel, tokens);
    }
    for (const axis of ['x', 'y'] as const) {
      if (!encoding[axis]) continue;
      const title = ir.axes[axis]?.title ?? null; // display wording only: unit codes in words, field names in sentence case
      encoding[axis].axis = {title: title === null ? null : unitLabel(title) === title && !unitCodeFor(title) ? sentenceCase(title) : unitLabel(title),
        // The y title reads horizontally above the axis, so a long unit stays legible in a short chart.
        ...(axis === 'y' ? {titleAngle: 0, titleAlign: 'left', titleBaseline: 'bottom', titleAnchor: 'end', titleX: 0, titleY: -8} : {}), labelOverlap: true, labelLimit: 80, labelAngle: 0, tickCount: 6};
      if (ir.scales[axis]) encoding[axis].scale = {type: ir.scales[axis]!.type === 'ordinal' ? 'point' : ir.scales[axis]!.type,
        ...(ir.scales[axis]!.domain ? {domain: ir.scales[axis]!.domain!.map(value => typeof value === 'string' ? placeLabel(value) : value)} : {}),
        ...(ir.scales[axis]!.zero !== null ? {zero: ir.scales[axis]!.zero} : {})};
    }
    if (encoding.color?.field) encoding.color = {...encoding.color, scale: encoding.color.scale ?? {domain: ir.scales.color?.domain?.map(placeLabel) ?? [],
      range: Array.from({length: 8}, (_, i) => tokens[`series_${i + 1}`])},
      legend: {title: null, orient: 'top', symbolSize: 48, labelLimit: Math.max(100, size.width - 70)}};
    if (layer.mark === 'line') encoding.strokeDash = {...encoding.strokeDash, legend: null};
    if (layer.mark === 'bar') {
      encoding.y.stack = null;
      encoding.x.scale.type = 'band';
      encoding.x.scale.paddingInner = 0.2;
    }
    const mark: Options = {type: layer.mark, invalid: 'break-paths-show-domains', aria: true};
    if (layer.mark === 'rect') {
      mark.opacity = 0.25;
      encoding.x.scale.type = 'band';
      encoding.color = undefined;
    }
    if (groupedBars && (layer.mark === 'bar' || layer.mark === 'rect')) {
      encoding.xOffset = {field: '_vw_series', scale: {domain: ir.scales.color!.domain!.map(placeLabel)}};
      encoding.x.scale.paddingInner = 0.2;
    }
    if (layer.mark === 'point' || layer.mark === 'bar') {
      for (const status of ['observed', 'provisional', 'estimated_publisher', 'estimated_chart_read', 'filled']) {
        if (layer.mark === 'point' && status === 'filled') continue;
        const values = rows.filter(row => row._vw_status === status && row._vw_y !== null);
        if (!values.length) continue;
        const hollow = status === 'estimated_publisher' || status === 'estimated_chart_read';
        layers.push({data: {values}, mark: {...mark, filled: layer.mark !== 'point' || !hollow,
          ...(layer.mark === 'point' ? {size: 58, shape: status === 'estimated_chart_read' ? 'diamond' : 'circle', strokeWidth: 2} : {}),
          ...(status === 'filled' ? {fillOpacity: 0, strokeWidth: 1.5} : {})},
          encoding: {...encoding, ...(status === 'filled' ? {stroke: encoding.color} : {}),
            ...(layer.mark === 'bar' ? {
              stroke: {...(status === 'filled' ? encoding.color : {value: null}),
                condition: {test: {field: '_vw_highlight', equal: 'selected'}, value: tokens.ink}},
              strokeWidth: {condition: {test: {field: '_vw_highlight', equal: 'selected'}, value: 3}, value: status === 'filled' ? 1.5 : 0},
            } : {}),
            opacity: {condition: {test: {field: '_vw_partial', equal: true}, value: 0.45}, value: 1}}});
      }
      // Supplied uncertainty endpoints only; no band is invented in the browser.
      const bounds = rows.filter(row => row._vw_low !== undefined && row._vw_high !== undefined);
      if (bounds.length) layers.push({data: {values: bounds}, mark: {type: 'rule'}, encoding: {...encoding,
        y: {field: '_vw_low', type: 'quantitative'}, y2: {field: '_vw_high'}, opacity: {value: 0.8}}});
    } else layers.push({data: {values: rows}, mark, encoding});
    if(labelEnds&&layer.mark==='line') {
      // Select existing endpoints in the supplied axis order. No interpolation,
      // calculations, or new values; source-row identity remains attached.
      const domain=ir.scales.x?.domain??[];
      for(const row of rows) {
        if(row._vw_y===null||row._vw_y===undefined)continue;
        const key=String(row._vw_series),previous=lineEnds.get(key);
        const position=domain.indexOf(row._vw_x), prior=previous?domain.indexOf(previous.row._vw_x):-1;
        if(!previous||position>=prior)lineEnds.set(key,{row,encoding});
      }
    }
  }
  if(labelEnds)for(const {row,encoding} of lineEnds.values())layers.push({data:{values:[row]},
    mark:{type:'text',align:'left',baseline:'middle',dx:8,fontSize:11,aria:true},
    encoding:{x:encoding.x,y:encoding.y,text:{field:'_vw_series',type:'nominal'},color:{value:tokens.ink}}});
  return {width: size.width, height: size.height, background: tokens.surface,
    padding: {left: 4, right: labelEnds?100:10, top: 8, bottom: 4}, autosize: {type: 'fit', contains: 'padding'},
    config: {font: tokens.font_ui, view: {stroke: null},
      axis: {labelFontSize: 11, titleFontSize: 11, titleFontWeight: 'normal', labelColor: tokens.ink_2,
        titleColor: tokens.ink_2, gridColor: tokens.hairline, tickColor: tokens.hairline, domainColor: tokens.hairline},
      legend: {labelFontSize: 11, labelColor: tokens.ink_2, symbolSize: 48, symbolStrokeWidth: 2}, line: {strokeWidth: 2},
      rule: {color: tokens.ink_2, strokeDash: [3, 3]}}, layer: layers};
}

let sequence = 0;
const svgNS = 'http://www.w3.org/2000/svg';
// Decorations are marked so a live resize can hand Vega back its own DOM, let it
// re-render in place, and then decorate again without duplicating anything.
const decor = (element: Element) => {element.setAttribute('data-vw-decor', ''); return element;};
function strip(handle: ChartHandle) {for (const element of handle.container.querySelectorAll('[data-vw-decor]')) element.remove();}
function datumOf(element: Element) {return (element as unknown as {__data__?: {datum?: Options}}).__data__?.datum;}
function enhance(handle: ChartHandle) {
  const svg = handle.container.querySelector('svg');
  if (!svg) return;
  const {prefix, tokens} = handle;
  const breakTicks = new Set<string>();
  const defs = decor(document.createElementNS(svgNS, 'defs')); svg.prepend(defs);
  // A unit axis title reads in words; its publisher code is a tooltip on the title's group.
  for (const text of svg.querySelectorAll('.role-axis-title text')) {
    const code = unitCodeFor(text.textContent);
    if (!code || !text.parentNode) continue;
    const tip = decor(document.createElementNS(svgNS, 'title')); tip.textContent = `Unit code: ${code}`; text.parentNode.append(tip);
  }
  for (const pattern of ['hatch', 'dots', 'segmented']) {
    const p = document.createElementNS(svgNS, 'pattern');
    p.id = `${prefix}-${pattern}`; p.setAttribute('patternUnits', 'userSpaceOnUse'); p.setAttribute('width', '7'); p.setAttribute('height', '7');
    const shape = document.createElementNS(svgNS, pattern === 'dots' ? 'circle' : 'path');
    if (pattern === 'dots') {shape.setAttribute('cx', '2'); shape.setAttribute('cy', '2'); shape.setAttribute('r', '1.2'); shape.setAttribute('fill', tokens.ink_2);}
    else {shape.setAttribute('d', pattern === 'hatch' ? 'M-1,1 L1,-1 M0,7 L7,0 M6,8 L8,6' : 'M0,0 V7');
      shape.setAttribute('stroke', tokens.ink_2); shape.setAttribute('stroke-width', '1');}
    p.append(shape); defs.append(p);
  }
  for (const element of handle.container.querySelectorAll<SVGGraphicsElement>('path,rect,circle')) {
    const datum = datumOf(element);
    const row = datum?._vw_source_row as ExecutionRow | undefined;
    if (!row || !datum) continue;
    const term = (datum._vw_missing ?? datum._vw_status) as keyof typeof markers;
    const isBar = !!element.closest('.mark-rect') && !datum._vw_missing;
    const pattern = isBar && term === 'estimated_chart_read' ? 'hatch' : markers[term]?.pattern;
    const isLine = element.closest('.mark-line');
    if (!isLine && ['hatch', 'dots', 'segmented'].includes(pattern) && (datum._vw_missing || element.closest('.mark-rect'))) {
      element.setAttribute('fill', `url(#${prefix}-${pattern})`);
      element.setAttribute('data-pattern', pattern);
    }
    if (term === 'source_failed') {element.setAttribute('stroke', tokens.critical); element.setAttribute('stroke-width', '1.5');}
    if (isLine || !datum._vw_row_id) continue;
    element.setAttribute('tabindex', '0'); element.setAttribute('role', 'button');
    element.setAttribute('aria-label', `${datum._vw_label}: ${datum._vw_display} ${unitLabel(datum._vw_unit)}; ${datum._vw_description ?? ''}.${datum._vw_highlight === 'selected' ? ' Focus country.' : ''} Open source`);
    if (datum._vw_highlight === 'selected') element.setAttribute('data-focus', 'true');
    else element.removeAttribute('data-focus');
    element.setAttribute('data-row-id', datum._vw_row_id);
    element.setAttribute('data-widget-id', datum._vw_widget_id);
    element.setAttribute('data-version', String(datum._vw_version));
    element.setAttribute('data-layer-id', datum._vw_layer);
    element.setAttribute('data-column', datum._vw_column ?? '');
    if (!handle.bound.has(element)) {
      handle.bound.add(element);
      // Read the element's current datum at event time: Vega may reuse the node after a resize.
      const open = () => {const d = datumOf(element), r = d?._vw_source_row as ExecutionRow | undefined;
        if (d && r) for (const listener of handle.listeners) listener({row: r, layerId: d._vw_layer, column: d._vw_column ?? null});};
      element.addEventListener('click', open);
      element.addEventListener('keydown', event => {if (event.key === 'Enter' || event.key === ' ') {event.preventDefault(); open();}});
    }
    // A native SVG title provides exact values without a second tooltip package.
    const title = decor(document.createElementNS(svgNS, 'title')); title.textContent = element.getAttribute('aria-label'); element.append(title);
    if (datum._vw_break && !breakTicks.has(String(datum._vw_x))) {
      breakTicks.add(String(datum._vw_x));
      // Position a flag on the existing axis; this is pixel layout, not a data transform.
      const xScale = handle.view.scale('x');
      const domain = xScale.domain(), index = domain.indexOf(datum._vw_x);
      const halfBand = typeof xScale.bandwidth === 'function' ? xScale.bandwidth() / 2 : 0;
      const here = xScale(datum._vw_x) + halfBand;
      const x = index > 0 ? (here + xScale(domain[index - 1]) + halfBand) / 2 : here;
      const y = handle.view.height();
      const tick = decor(document.createElementNS(svgNS, 'line'));
      tick.setAttribute('x1', String(x)); tick.setAttribute('x2', String(x));
      tick.setAttribute('y1', String(y + 1)); tick.setAttribute('y2', String(y + 8));
      tick.setAttribute('stroke', tokens.ink_2); tick.setAttribute('data-break-tick', String(datum._vw_x));
      const label = decor(document.createElementNS(svgNS, 'text'));
      label.setAttribute('x', String(x + 4)); label.setAttribute('y', String(y + 8));
      label.setAttribute('font-size', '10'); label.setAttribute('fill', tokens.ink_2);
      label.textContent = 'b';
      element.parentNode?.append(tick, label);
    }
    if (datum._vw_status === 'provisional') {
      const text = decor(document.createElementNS(svgNS, 'text'));
      const box = element.getBBox();
      text.setAttribute('x', String(box.x + box.width + 3)); text.setAttribute('y', String(box.y - 3));
      if (element.getAttribute('transform')) text.setAttribute('transform', element.getAttribute('transform')!);
      text.setAttribute('font-size', '10'); text.setAttribute('fill', tokens.ink_2); text.setAttribute('pointer-events', 'none');
      text.textContent = 'p';
      const tick = decor(document.createElementNS(svgNS, 'line'));
      tick.setAttribute('x1', String(box.x + box.width / 2)); tick.setAttribute('x2', String(box.x + box.width / 2));
      tick.setAttribute('y1', String(box.y - 4)); tick.setAttribute('y2', String(box.y));
      tick.setAttribute('stroke', tokens.ink_2); tick.setAttribute('data-provisional-tick', 'true');
      if (element.getAttribute('transform')) tick.setAttribute('transform', element.getAttribute('transform')!);
      element.parentNode?.append(tick, text);
    }
    if (datum._vw_partial && datum._vw_coverage) {
      const label = decor(document.createElementNS(svgNS, 'text')), box = element.getBBox();
      label.setAttribute('x', String(box.x + box.width / 2)); label.setAttribute('y', String(box.y - 7));
      label.setAttribute('text-anchor', 'middle'); label.setAttribute('font-size', '10');
      label.setAttribute('fill', tokens.ink_2); label.setAttribute('pointer-events', 'none');
      label.setAttribute('data-coverage-label', 'true');
      if (element.getAttribute('transform')) label.setAttribute('transform', element.getAttribute('transform')!);
      label.textContent = datum._vw_coverage;
      element.parentNode?.append(label);
    }
  }
  gapSegments(handle);
}

function gapSegments(handle: ChartHandle) {
  if (!handle.gapRows?.length) return;
  const marks = [...handle.container.querySelectorAll<SVGPathElement>('.mark-symbol.role-mark path')];
  const parent = marks[0]?.parentElement?.parentElement;
  if (!parent) return;
  const group = decor(document.createElementNS(svgNS,'g'));
  group.setAttribute('aria-hidden','true'); group.setAttribute('pointer-events','none');
  const scale = handle.view.scale('x');
  const halfBand = typeof scale.bandwidth === 'function' ? scale.bandwidth()/2 : 0;
  const drawn = new Set<string>();
  for (const row of handle.gapRows) {
    const series = placeLabel(String(row.values._vw_series));
    const x = scale(placeLabel(String(row.values._vw_x))) + halfBand;
    if (!Number.isFinite(x)) continue;
    const points = marks.flatMap(mark => {
      const item = (mark as unknown as {__data__?:{x:number;y:number}}).__data__;
      return datumOf(mark)?._vw_series === series && item && Number.isFinite(item.x) && Number.isFinite(item.y) ? [item] : [];
    }).sort((a,b)=>a.x-b.x);
    const before = points.filter(point=>point.x<x).at(-1), after = points.find(point=>point.x>x);
    // Internal gaps join existing endpoint pixels only. At an open end, put a
    // dashed interval on the baseline; never suggest a value for an absent point.
    const x1 = before?.x ?? x-halfBand, x2 = after?.x ?? x+halfBand;
    const y1 = before && after ? before.y : handle.view.height();
    const y2 = before && after ? after.y : handle.view.height();
    const key = JSON.stringify([series,x1,x2]);
    if (drawn.has(key)) continue;
    drawn.add(key);
    const path = document.createElementNS(svgNS,'path');
    path.setAttribute('data-gap-segment',series);
    path.setAttribute('d',`M${x1},${y1}L${x2},${y2}`);
    path.setAttribute('fill','none'); path.setAttribute('stroke',handle.tokens.missing);
    path.setAttribute('stroke-width','2'); path.setAttribute('stroke-dasharray','4 4');
    group.append(path);
  }
  parent.append(group);
}

export async function render(ir: ViewIR, tables: ViewRenderTables, supplied: ViewThemeTokens, container: HTMLElement, size: ViewPixelSize): Promise<ChartHandle> {
  const {parse, View} = await import('vega');
  const {compile} = await import('vega-lite');
  const tokens = {...defaultTokens, ...supplied};
  const spec = specification(ir, tables, tokens, size);
  const compiled = compile(spec as TopLevelSpec).spec;
  // Each asynchronous mount owns its own node; a late cancelled render cannot
  // clear a newer view that was mounted into the same React container.
  const mount = document.createElement('div'); container.append(mount);
  const view = new View(parse(compiled), {renderer: 'svg', container: mount, hover: true});
  const handle: ChartHandle = {view, container: mount, listeners: new Set(), tokens, prefix: `vw-${++sequence}`, bound: new WeakSet(), size,
    gapRows: ir.layers.some(layer=>layer.mark==='line') ? tables.gaps : undefined,
    series: ir.scales.color?.domain?.map(value=>placeLabel(String(value))),
    dispose() {this.disposed = true; this.stopArrival?.(); view.finalize(); mount.remove(); this.listeners.clear();}};
  try {await view.runAsync(); enhance(handle); return handle;}
  catch (error) {handle.dispose(); throw error;}
}
// Resize the live view in place (Vega View API: width/height, then resize() for autosize "fit").
// Calls are serialized and coalesced: only the latest requested size is laid out.
export function resize(handle: ChartHandle, size: ViewPixelSize): Promise<void> {
  handle.next = size;
  if (handle.resizing) return handle.resizing;
  const step = async () => {
    while (handle.next && !handle.disposed) {
      const next: ViewPixelSize = handle.next; handle.next = undefined;
      if (next.width === handle.size.width && next.height === handle.size.height) continue;
      handle.stopArrival?.();
      handle.size = next;
      strip(handle);
      await handle.view.width(next.width).height(next.height).resize().runAsync();
      if (!handle.disposed) enhance(handle);
    }
  };
  handle.resizing = step().finally(() => {handle.resizing = undefined;});
  return handle.resizing;
}
export function highlight(handle: ChartHandle, selection: SelectionMarkKey[]) {
  for (const mark of handle.container.querySelectorAll<SVGElement>('[data-row-id]')) {
    const selected = selection.some(s => s.row_id === mark.dataset.rowId && s.widget_id === mark.dataset.widgetId &&
      String(s.version) === mark.dataset.version && s.layer_id === mark.dataset.layerId && (s.column ?? '') === mark.dataset.column);
    mark.classList.toggle('vw-selected-mark', selected);
    mark.setAttribute('aria-pressed', String(selected));
  }
}
export function on(handle: ChartHandle, _kind: 'open', callback: (draft: Draft) => void) {handle.listeners.add(callback); return () => handle.listeners.delete(callback);}
export function dispose(handle: ChartHandle) {handle.dispose();}

/** The signature decorates Vega's rendered pixels, never its data or source rows.
 * Dashed paths reveal through a clip so their missing/estimated pattern stays honest. */
export function animateArrival(handle: ChartHandle, arrival: Arrival) {
  const document = handle.container.ownerDocument;
  const noop = () => {};
  if (!consumeArrival(document, 'line-to-chart', arrival.widgetId, arrival.live)
    || reducedMotion(document) || handle.disposed) return noop;
  const paths = [...handle.container.querySelectorAll<SVGPathElement>('.mark-line path,[data-gap-segment]')];
  if (!paths.length || !paths[0].animate) return noop;
  const style = document.defaultView!.getComputedStyle(handle.container.parentElement!);
  const ms = (token: `--motion-${string}`) => motionMilliseconds(handle.container.parentElement!, token);
  const draw = ms('--motion-draw'), quick = ms('--motion-quick'), stagger = ms('--motion-stagger');
  // Missing tokens are a still chart, never an unbounded or arbitrary animation.
  if (![draw, quick, stagger].every(Number.isFinite) || !draw) return noop;
  const track = style.getPropertyValue('--ease-track').trim(), out = style.getPropertyValue('--ease-out').trim();
  const coordinates = (path: SVGPathElement) => [...(path.getAttribute('d') ?? '').matchAll(/([ML])([+-]?(?:\d*\.)?\d+(?:e[+-]?\d+)?)[, ]+([+-]?(?:\d*\.)?\d+(?:e[+-]?\d+)?)/gi)]
    .map(match => ({x:Number(match[2]), y:Number(match[3])}));
  const xs = paths.flatMap(path => coordinates(path).map(point => point.x));
  const left = Math.min(...xs), right = Math.max(...xs);
  const progress = (x: number) => Math.max(0, Math.min(1, (x-left) / Math.max(1,right-left)));
  const animations: Animation[] = [], restores: (() => void)[] = [];
  const series = new Map<string, number>((handle.series ?? []).map((name,i)=>[name,i]));
  const morphing = new Set<string>();
  let finished = false;
  let unwatch = noop;
  const stop = () => {if (finished) return; finished = true; animations.forEach(a => a.cancel()); restores.forEach(restore => restore()); unwatch();};
  handle.stopArrival = stop;
  const animate = (node: Element, frames: Keyframe[], duration: number, delay = 0, easing = track) => {
    animations.push(node.animate(frames, {id:'line-to-chart', duration, delay, easing, fill:'backwards'}));
  };
  try {
    for (const node of handle.container.querySelectorAll('.role-axis,.role-legend')) animate(node, [{opacity:0},{opacity:1}], quick, 0, out);
    paths.forEach(path => {
      const color = path.getAttribute('stroke') ?? '';
      const datum = datumOf(path);
      const key = path.getAttribute('data-gap-segment') ?? String(datum?._vw_series ?? color);
      if (!series.has(key)) series.set(key, series.size);
      const delay = Math.min(series.get(key)!, 4) * stagger;
      const points = coordinates(path);
      const start = points.length ? progress(Math.min(...points.map(point=>point.x))) : 0;
      const end = points.length ? progress(Math.max(...points.map(point=>point.x))) : 1;
      const timeline = (from: Keyframe, to: Keyframe): Keyframe[] => [from, {...from, offset:start}, {...to, offset:end}, to];
      const dash = path.getAttribute('stroke-dasharray');
      const dashed = dash && !/^1[, ]+0$/.test(dash);
      const d = path.getAttribute('d') ?? '';
      // Vega's default linear interpolation uses absolute M/L commands. Other
      // interpolators use the same draw without morphing incompatible commands.
      const canMorph = series.get(key) === 0 && /^[ML\d.,eE+\s-]+$/.test(d)
        && document.defaultView?.CSS?.supports?.('d', `path("${d}")`);
      const flat = d.replace(/([ML])([+-]?(?:\d*\.)?\d+(?:e[+-]?\d+)?)[, ]+([+-]?(?:\d*\.)?\d+(?:e[+-]?\d+)?)/gi,
        (_match,command,x) => `${command}${x},${handle.view.height() * .62}`);
      if (canMorph) {
        morphing.add(key);
        // Keep the completed working track visible as it bends. Normalising its
        // dash length here would turn missing/estimated intervals into solids.
        const missing = path.hasAttribute('data-gap-segment');
        animate(path,[{d:`path("${flat}")`,...(!missing?{stroke:style.getPropertyValue('--accent').trim()}:{})},
          {d:`path("${d}")`,...(!missing?{stroke:color}:{})}],draw,delay);
        return;
      }
      if (dashed) {
        // clip-path operates on SVG geometry, leaving stroke-dasharray untouched.
        animate(path, timeline({clipPath:'inset(0 100% 0 0)'},{clipPath:'inset(0 0% 0 0)'}), draw, delay);
        return;
      }
      const length = path.getAttribute('pathLength');
      const oldDash = path.style.strokeDasharray;
      path.setAttribute('pathLength','1'); path.style.strokeDasharray = '1';
      restores.push(() => {if (length === null) path.removeAttribute('pathLength'); else path.setAttribute('pathLength',length); path.style.strokeDasharray = oldDash;});
      animate(path, timeline({strokeDashoffset:1},{strokeDashoffset:0}), draw, delay);
    });
    for (const mark of handle.container.querySelectorAll<SVGGraphicsElement>('.mark-symbol.role-mark path')) {
      const datum = datumOf(mark), key = String(datum?._vw_series ?? mark.getAttribute('stroke') ?? mark.getAttribute('fill'));
      const delay = Math.min(series.get(key) ?? 0, 4) * stagger;
      const item = (mark as unknown as {__data__?:{x?:number}}).__data__;
      const fraction = morphing.has(key) ? .99 : Math.min(.99, progress(item?.x ?? left));
      animate(mark,[{opacity:0},{opacity:0,offset:fraction},{opacity:1,offset:Math.min(1,fraction+.01)},{opacity:1}],draw,delay);
    }
    unwatch = watchMotion(document, () => {if (reducedMotion(document)) stop();});
    void Promise.all(animations.map(animation => animation.finished)).then(stop, stop);
  } catch {stop();} // A browser without a supported effect still gets the complete chart.
  return stop;
}
