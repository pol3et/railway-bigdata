// Display-only wording. Stored values, codes and server text are never changed; these helpers
// only decide how a code or an already-computed number is shown, with the exact form kept
// available (for example in a title attribute).

import { GEO_LABELS as placeWords, UNIT_LABELS as unitWords } from '../generated/display-labels';
import type { ExecutionRow } from '../generated/contracts';

/** Words for a unit code, or the code itself when it is not a known code. */
export function unitLabel(code: string | null | undefined): string {
  if (!code) return '';
  return unitWords[code] ?? code;
}
/** "thousand tonnes (THS_T)" for a known code, otherwise the text unchanged. */
export function unitTitle(code: string | null | undefined): string {
  if (!code) return '';
  return unitWords[code] ? `${unitWords[code]} (${code})` : code;
}
/** The unit code behind unit words (or a code itself), for a tooltip; undefined for other text. */
export function unitCodeFor(text: string | null | undefined): string | undefined {
  if (!text) return undefined;
  if (unitWords[text]) return text;
  return Object.keys(unitWords).find(code => unitWords[code] === text);
}
/** First letter upper-case, for axis titles that are field names such as "period". */
export function sentenceCase(text: string): string {
  return text ? text[0].toUpperCase() + text.slice(1) : text;
}

/** Words for a series name whose first part is a place code ("AT · reporting members"), otherwise unchanged. */
export function placeLabel(text: string): string {
  const [head, ...rest] = text.split(' · ');
  const label = Object.hasOwn(placeWords, head) ? placeWords[head] : undefined;
  return label ? [label, ...rest].join(' · ') : text;
}
const months = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
/** "2009-Q4" as "Q4 2009", "2009-03" as "March 2009", "2009-S1" as "H1 2009"; anything else unchanged. */
export function periodLabel(text: string): string {
  let match = /^(\d{4})-?Q([1-4])$/.exec(text);
  if (match) return `Q${match[2]} ${match[1]}`;
  match = /^(\d{4})-?[SH]([12])$/.exec(text);
  if (match) return `H${match[2]} ${match[1]}`;
  match = /^(\d{4})-?M?(0[1-9]|1[0-2])$/.exec(text);
  if (match) return `${months[Number(match[2]) - 1]} ${match[1]}`;
  return text;
}
/** Thousands separators on a plain decimal string, by digit position only (no floating point). */
export function groupDigits(text: string): string {
  const match = /^(-?)(\d+)(\.\d+)?$/.exec(text);
  if (!match) return text;
  return match[1] + match[2].replace(/\B(?=(\d{3})+$)/g, ',') + (match[3] ?? '');
}

const presetNames: Record<string, string> = { key_number: 'Key number', line: 'Line chart', bar: 'Bar chart',
  table: 'Table', source_comparison: 'Source comparison' };
export function presetLabel(preset: string): string {
  return presetNames[preset] ?? sentenceCase(preset.replaceAll('_', ' '));
}

// Round a plain decimal string half away from zero using digit arithmetic only, so the
// display never goes through binary floating point.
function roundDecimal(text: string, places: number): string {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(text);
  if (!match) return text;
  const [, sign, whole, fraction = ''] = match;
  if (fraction.length <= places) return text;
  const digits = (whole + fraction.slice(0, places)).split('').map(Number);
  if (Number(fraction[places]) >= 5) {
    let i = digits.length - 1;
    while (i >= 0 && digits[i] === 9) { digits[i] = 0; i--; }
    if (i < 0) digits.unshift(1); else digits[i] += 1;
  }
  const all = digits.join('');
  const head = all.slice(0, all.length - places) || '0', tail = all.slice(all.length - places);
  const result = places ? `${head}.${tail}` : head;
  return /^0(\.0+)?$/.test(result) ? result : sign + result;
}

/** Match chart display precision while leaving stored decimal strings untouched. */
export function displayDecimal(value: string | number, places: number): string {
  return groupDigits(roundDecimal(String(value), places));
}

export type TextPiece = { text: string; exact?: string };
/** Split prose so long percentages show rounded to one decimal; each rounded piece keeps its exact text. */
export function roundPercents(text: string, places = 1): TextPiece[] {
  const pieces: TextPiece[] = [];
  let last = 0;
  for (const match of text.matchAll(/(-?\d+\.\d+)%/g)) {
    const rounded = roundDecimal(match[1], places);
    if (rounded === match[1]) continue;
    if (match.index! > last) pieces.push({ text: text.slice(last, match.index) });
    pieces.push({ text: `${rounded}%`, exact: match[0] });
    last = match.index! + match[0].length;
  }
  if (last < text.length) pieces.push({ text: text.slice(last) });
  return pieces;
}

/** Format server-owned endpoints and changes; never derive numbers from chart coordinates. */
export function annotationText(values: ExecutionRow['values']): string {
  const fallback = String(values._vw_text ?? '');
  const first = values._vw_first_value, last = values._vw_last_value;
  const start = values._vw_first_period, end = values._vw_last_period;
  const observed = values._vw_observed, expected = values._vw_expected;
  const difference = values._vw_difference, percent = values._vw_percent_change;
  const decimalOrNull = (v: unknown): v is string | null => v === null || (typeof v === 'string' && /^-?\d+(\.\d+)?$/.test(v));
  if (values._vw_kind !== 'summary' || typeof start !== 'string' || typeof end !== 'string'
      || typeof observed !== 'number' || typeof expected !== 'number'
      || !decimalOrNull(first) || !decimalOrNull(last) || !decimalOrNull(difference) || !decimalOrNull(percent)
      || typeof values._vw_series_label !== 'string' || typeof values._vw_unit_label !== 'string') return fallback;
  const label = placeLabel(values._vw_series_label);
  const unit = values._vw_unit_label;
  const period = ({ A: 'year', Q: 'quarter', M: 'month' } as Record<string, string>)[String(values._vw_frequency)] ?? 'period';
  const prefix = label ? `${label}: ` : '';
  const firstText = first === null ? String(values._vw_first_missing_label ?? 'Not observed') : groupDigits(first) + (unit ? ` ${unit}` : '');
  const lastText = last === null ? String(values._vw_last_missing_label ?? 'Not observed') : groupDigits(last) + (first === null && unit ? ` ${unit}` : '');
  if (start === end) {
    const coverage = observed ? `Only one ${period} observed` : `No ${period} observed`;
    return `${prefix}${firstText} in ${start}. ${coverage}; change unavailable.`;
  }
  const signed = (value: string, isPercent = false) => {
    const magnitude = value.replace(/^-/, '');
    const rounded = isPercent ? roundDecimal(magnitude, 1) : magnitude;
    const fixed = isPercent && !rounded.includes('.') ? `${rounded}.0` : rounded;
    return (value.startsWith('-') ? '-' : '+') + groupDigits(fixed);
  };
  let text = `${prefix}From ${firstText} in ${start} to ${lastText} in ${end}`;
  if (difference !== null) {
    const change = percent === null ? 'percentage unavailable' : `${signed(percent, true)}%`;
    text += `: ${signed(difference)} (${change}).`;
  } else {
    const reason = String(values._vw_change_unavailable ?? 'endpoints unavailable').replace(/\.+$/, '');
    text += `. Change unavailable: ${reason}.`;
  }
  const plural = expected === 1 ? period : `${period}s`;
  return text + (observed === expected ? ` All ${expected} ${plural} observed.`
    : ` ${observed} of ${expected} ${plural} observed; ${expected - observed} missing.`);
}
