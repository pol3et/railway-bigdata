import React from 'react';
import {createRoot} from 'react-dom/client';
import {ApprovalCard} from '../Approvals';
import type {SavedWorkApproval} from '../../generated/contracts';

declare global {interface Window {
  drawApproval: (proposal: SavedWorkApproval) => void;
  decisions: string[];
}}
const root = createRoot(document.getElementById('root')!);
window.decisions = [];
window.drawApproval = proposal => root.render(<ApprovalCard proposal={proposal}
  onDecision={decision => window.decisions.push(decision)}/>);
