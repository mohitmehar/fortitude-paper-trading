import { redirect } from 'next/navigation';

/** `/trade` is not a screen of its own: the Trade tab opens the ticket. */
export default function TradeIndex(): never {
  redirect('/trade/ticket');
}
