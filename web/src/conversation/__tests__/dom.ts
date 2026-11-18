// Radix chooses its layout-effect implementation at import time, like a browser.
// Initialize the DOM before importing components; each test still owns its root.
import {JSDOM} from 'jsdom';
const environment=new JSDOM('<!doctype html><html><body></body></html>',{url:'https://example.org'});
Object.assign(globalThis,{window:environment.window,document:environment.window.document,NodeFilter:environment.window.NodeFilter,
  ResizeObserver:class {observe(){} unobserve(){} disconnect(){}}});
