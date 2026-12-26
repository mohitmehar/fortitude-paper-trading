/**
 * Repeat `read` every `ms` while the tab is visible, and once more as soon as
 * it becomes visible again. Nothing is read while it is hidden: every read is
 * a web function call and an api request, and a tab left open in the
 * background would otherwise keep paying for prices nobody is looking at.
 * Returns the cleanup for a `useEffect`.
 */
export function pollWhileVisible(read: () => void, ms: number): () => void {
  const tick = () => {
    if (document.visibilityState === 'visible') read();
  };
  const timer = window.setInterval(tick, ms);
  document.addEventListener('visibilitychange', tick);
  return () => {
    window.clearInterval(timer);
    document.removeEventListener('visibilitychange', tick);
  };
}
