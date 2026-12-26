'use client';

import { NEW_RULE_EVENT } from './composer';

/**
 * "+ New rule" (design `rules.html`): there is one composer on the page, so a
 * new rule is that composer, cleared, scrolled into view and focused. It saves
 * nothing. The composer is often already on screen, so the box also lights up
 * for a moment: a tap that changes nothing visible reads as a broken button.
 */
export function NewRuleButton() {
  return (
    <button
      type="button"
      onClick={() => {
        window.dispatchEvent(new Event(NEW_RULE_EVENT));
        const box = document.getElementById('rule-words');
        if (box === null) return;
        box.scrollIntoView({ behavior: 'smooth', block: 'center' });
        box.focus({ preventScroll: true });
        const ring = box.closest('div');
        if (ring !== null) {
          ring.classList.add('ring-4', 'ring-kisa-soft', 'border-kisa');
          window.setTimeout(
            () => ring.classList.remove('ring-4', 'ring-kisa-soft', 'border-kisa'),
            1400,
          );
        }
      }}
      className="bg-hover hover:bg-line text-fg inline-flex min-h-11 items-center rounded-full px-4 text-sm font-semibold"
    >
      + New rule
    </button>
  );
}
