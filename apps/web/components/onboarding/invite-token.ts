/** The token in an emailed `/invite/<token>` link, or the token pasted on its own. */
export function inviteToken(pasted: string): string | null {
  const text = pasted.trim();
  const fromLink = /\/invite\/([^/?#\s]+)/.exec(text);
  const token = fromLink ? decodeURIComponent(fromLink[1]) : text;
  return /^[0-9a-f-]{36}\.[A-Za-z0-9_-]+$/i.test(token) ? token : null;
}
