// Display-only wording. Stored values, codes and server text are never changed; these helpers
// only decide how a code or an already-computed number is shown, with the exact form kept
// available (for example in a title attribute).

// Publisher unit codes held by the catalogue (see catalogue/reference.py), in words.
const unitWords: Record<string, string> = {
  THS_T: 'thousand tonnes', MIO_T: 'million tonnes', T: 'tonnes',
  MIO_PKM: 'million passenger-km', THS_PKM: 'thousand passenger-km',
  THS_PAS: 'thousand passengers', MIO_PAS: 'million passengers',
  MIO_TKM: 'million tonne-km', THS_TKM: 'thousand tonne-km',
  MIO_VKM: 'million vehicle-km', THS_TRKM: 'thousand train-km', MIO_TRKM: 'million train-km',
  KM: 'kilometres', NR: 'number', PC: 'percent', EUR: 'euro', MIO_EUR: 'million euro',
};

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

// Country and aggregate codes held by the catalogue, matching the place words used on the labelling page.
const placeWords: Record<string, string> = {
  AT: 'Austria', HU: 'Hungary', DE: 'Germany', CZ: 'Czechia', SK: 'Slovakia', PL: 'Poland', SI: 'Slovenia',
  CH: 'Switzerland', IT: 'Italy', FR: 'France', NL: 'Netherlands', BE: 'Belgium', RO: 'Romania', HR: 'Croatia',
  EU27_2020: 'European Union (27)', EU28: 'European Union (28)', EA20: 'Euro area (20)',
};
/** Words for a series name whose first part is a place code ("AT · reporting members"), otherwise unchanged. */
export function placeLabel(text: string): string {
  const [head, ...rest] = text.split(' · ');
  return placeWords[head] ? [placeWords[head], ...rest].join(' · ') : text;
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
