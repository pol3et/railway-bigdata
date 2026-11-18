import React from 'react';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { renderToStaticMarkup } from 'react-dom/server';
import { JSDOM } from 'jsdom';
import { Interpretation } from '../../conversation/Interpretation';

for (const prefix of ['', 'Understood as: ']) {
  test(`reading label occurs once for ${prefix ? 'legacy' : 'current'} saved readings`, () => {
    const html = renderToStaticMarkup(<Interpretation reportId="report" interpretation={{understood: {
      storedAskRef: {askId: 'ask', version: 1}, text: prefix + 'Rail passengers; Hungary; 2015 to 2020.',
      notApplied: [], focusClaimIds: [],
    }}}/>);
    const text = new JSDOM(html).window.document.body.textContent!;
    assert.equal(text.match(/Understood as:/g)?.length, 1);
    assert.match(text, /Rail passengers; Hungary; 2015 to 2020\./);
  });
}
