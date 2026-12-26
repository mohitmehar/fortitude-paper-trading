import { ShowMeAround } from '@/components/kisa';
import { ChatTrade } from '@/components/kisa/chat-trade';

export const metadata = { title: 'Chat trade · Fortitude' };

/**
 * Chat trade, the third way into Trade (`docs/design/kisa/chat.html`).
 *
 * He types what he wants and Kisa turns it into something he checks: a trade
 * card from the engine, a limit, a rule read back line by line, a backtest of
 * a saved rule, or an answer. The model only labels the message; code builds
 * every card and only his slide places anything (CLAUDE.md rules 3 and 4).
 */
export default function ChatTradePage() {
  return (
    <div className="mx-auto flex w-full max-w-[680px] flex-col">
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]">
            Trade · three ways
          </p>
          <h1 className="text-[28px] font-bold leading-[1.1] sm:text-[34px]">Chat trade</h1>
          <p className="text-fg-2 mt-1.5 text-[15px]">
            Type what you want. Kisa turns it into a card you can check, change and slide. Rupees
            first, on live prices, with paper money.
          </p>
        </div>
        <ShowMeAround />
      </div>
      <ChatTrade />
    </div>
  );
}
