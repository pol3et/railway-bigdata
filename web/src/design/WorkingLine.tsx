import React from 'react';

export type WorkingStep = {
  id: string;
  label: string;
  status: 'pending' | 'running' | 'done' | 'failed' | 'stopped' | 'timed_out';
};

/** P2 supplies real plan/step state. Time never advances a station. Only a
 * genuinely running step has a runner; callers own any live announcement. */
export function WorkingLine({ steps }: { steps: readonly WorkingStep[] }) {
  if (!steps.length) return null;
  const failed = steps.findIndex(step => ['failed','stopped','timed_out'].includes(step.status));
  const running = failed < 0 ? steps.findIndex(step => step.status === 'running') : -1;
  const current = steps[failed >= 0 ? failed : running >= 0 ? running : steps.length - 1];
  const x = (index: number) => 22 + index * 30;
  // ES2022 target: no Array.prototype.findLastIndex.
  const previous = steps.slice(0, Math.max(running, 0)).map(step => step.status).lastIndexOf('done');
  const label = failed >= 0 ? `Stopped at: ${current.label}`
    : running >= 0 && !current.label.endsWith('…') ? `${current.label}…` : current.label;
  return <div className="working-line" role="group" aria-label="Work progress" data-state={failed >= 0 ? 'failed' : running >= 0 ? 'running' : 'rest'}>
    <svg viewBox={`0 0 ${x(steps.length - 1) + 6} 20`} width={x(steps.length - 1) + 6} height="20" aria-hidden="true">
      <line className="working-line-track" x1={2} y1={10} x2={x(steps.length - 1)} y2={10} />
      {steps.map((step, i) => <g key={step.id}>
        {i > 0 && step.status === 'done' && steps[i - 1].status === 'done'
          && <line className="working-line-done" x1={x(i - 1)} y1={10} x2={x(i)} y2={10} />}
        <circle data-station={step.id} data-state={step.status} cx={x(i)} cy={10} r={4} />
        {['failed','stopped','timed_out'].includes(step.status) && <path className="working-line-cross" d={`M${x(i) - 2} 8l4 4m0-4l-4 4`} />}
      </g>)}
      {running >= 0 && <line key={current.id} className="working-line-runner"
        x1={previous < 0 ? 2 : x(previous) + 5} y1={10} x2={previous < 0 ? 8 : x(previous) + 11} y2={10}
        style={{ '--working-distance': `${Math.max(0, x(running) - (previous < 0 ? -3 : x(previous)) - 16)}px` } as React.CSSProperties} />}
    </svg>
    <span className="working-line-label">{label}</span>
    <ol className="sr-only">{steps.map(step => <li key={step.id}>{step.label}: {step.status==='timed_out'?'timed out':step.status}</li>)}</ol>
  </div>;
}
