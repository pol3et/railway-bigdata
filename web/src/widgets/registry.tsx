import React from 'react';
import type { ViewModule } from '../generated/view-module';
import type { WidgetSpecView } from '../generated/contracts';
import { ChartView, ComparisonView, KeyNumberView, TableView, Skeleton, describe } from './views';

export const registry: Record<WidgetSpecView['preset'], ViewModule<React.ReactNode>> = {
  key_number: {preset: 'key_number', irVersion: 1, label: 'Key number', icon: 'number', Renderer: KeyNumberView, Skeleton, describe, emits: ['point']},
  line: {preset: 'line', irVersion: 1, label: 'Line', icon: 'line', Renderer: ChartView, Skeleton, describe, emits: ['point']},
  bar: {preset: 'bar', irVersion: 1, label: 'Bar', icon: 'bar', Renderer: ChartView, Skeleton, describe, emits: ['point']},
  table: {preset: 'table', irVersion: 1, label: 'Table', icon: 'table', Renderer: TableView, Skeleton, describe, emits: ['row', 'cell']},
  source_comparison: {preset: 'source_comparison', irVersion: 1, label: 'Source comparison', icon: 'compare', Renderer: ComparisonView, Skeleton, describe, emits: ['cell', 'row']},
};
