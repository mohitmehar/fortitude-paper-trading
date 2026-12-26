/**
 * A signed-in device in words a person uses: "Chrome on Windows", not the
 * browser's long user-agent string.
 *
 * Two jobs. The proxy sends `deviceLabel(userAgent)` as the user agent when a
 * session is created (the api keeps only the first 80 characters, and a
 * Chrome string is cut before the word "Chrome"), and Settings runs the same
 * function over whatever the api returns, so an older, longer string and a
 * label already made both read the same.
 */

const OS: readonly [RegExp, string][] = [
  [/Windows/i, 'Windows'],
  [/Android/i, 'Android'],
  [/iPhone|iPad|iPod|iOS/i, 'iPhone'],
  [/Mac OS X|Macintosh/i, 'Mac'],
  [/CrOS/i, 'Chromebook'],
  [/Linux|X11/i, 'Linux'],
];

/** Order matters: Edge and Opera also say "Chrome", Chrome also says "Safari". */
const BROWSER: readonly [RegExp, string][] = [
  [/Edg(?:e|A|iOS)?\//, 'Edge'],
  [/OPR\/|Opera/, 'Opera'],
  [/SamsungBrowser\//, 'Samsung Internet'],
  [/Firefox\/|FxiOS\//, 'Firefox'],
  [/Chrome\/|CriOS\//, 'Chrome'],
  [/Safari\//, 'Safari'],
];

const UNNAMED = 'A device we could not name';

export function deviceLabel(userAgent: string | null | undefined): string {
  const text = (userAgent ?? '').trim();
  if (text === '' || /^unknown device$/i.test(text)) return UNNAMED;
  // Already a label (no browser string to read): keep it.
  if (!/Mozilla\/|AppleWebKit|Gecko|Mobile/i.test(text)) {
    if (/^(node|undici|curl|python)/i.test(text)) return UNNAMED;
    return text;
  }
  const os = OS.find(([re]) => re.test(text))?.[1];
  const browser = BROWSER.find(([re]) => re.test(text))?.[1];
  if (browser && os) return `${browser} on ${os}`;
  if (browser) return browser;
  if (os) return `A browser on ${os}`;
  return UNNAMED;
}
