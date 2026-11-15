'use client';
import React from 'react';
import type { RendererHost } from '../board/types';
import type { Selection, SelectionMarkKey, StreamClientWidget, ViewThemeTokens, WidgetSpecView } from '../generated/contracts';
import { registry } from './registry';
import { Controls, type ControlAction } from './Controls';
import { Empty, Failure, Skeleton } from './views';

export type HostOptions = {
  onSelect: (selection: Selection) => void; onOpenMark: (mark: SelectionMarkKey) => void;
  onEdit?: (action: ControlAction) => Promise<void>;
  allowedPresets?: (widget: StreamClientWidget) => WidgetSpecView['preset'][];
  highlight?: SelectionMarkKey[]; tokens?: ViewThemeTokens;
};
const noTokens: ViewThemeTokens = {};
export function createRendererHost(options: HostOptions): RendererHost {
  return {
    supports: (preset, version = 1) => preset in registry && version === 1,
    skeleton: () => <Skeleton/>,
    render(widget, size) {
      if (widget.state === 'error') return <Failure message={widget.diagnostics.map(d => d.message).join(' ') || 'The stored result could not be loaded.'}/>;
      if (widget.state === 'empty') return <Empty/>;
      if (!widget.spec) return <Skeleton/>;
      const module = registry[widget.spec.view.preset];
      if (!module) return <Failure message="This view is not available in this build."/>;
      return <div className="vw-root"><module.Renderer ir={widget.spec.view.ir} tables={widget.renderTables} cells={widget.cells}
        size={size} tokens={options.tokens ?? noTokens} highlight={options.highlight ?? []}
        onSelect={options.onSelect} onOpenMark={options.onOpenMark}/></div>;
    },
    controls(widget) {
      if (!widget.spec || !options.onEdit) return null;
      const spec = widget.spec;
      const base = spec.params.find(p => p.binds.some(b => b.field === 'base_period'));
      return <Controls widgetId={widget.widgetId} version={widget.version} preset={spec.view.preset}
        allowedPresets={options.allowedPresets?.(widget) ?? [spec.view.preset]}
        basePeriod={base && typeof base.value === 'string' ? base.value : undefined}
        basePeriods={base?.domain?.values.length ? base.domain.values :
          [...new Set(widget.renderTables.main.map(row => String(row.values._vw_x ?? '')).filter(Boolean))].sort()}
        onEdit={options.onEdit}/>;
    },
  };
}
