# Fortitude

A paper trading app for Indian traders. You practise gold, silver, oil and US-stock perps at live prices with virtual rupees. No real money, no broker account, no real orders.

**The idea:** most trading apps ask "how much do you want to buy?". Fortitude first asks how much you are willing to lose. You name the rupees and the app works out the size, sets the stop-loss and shows the most you can lose before you approve anything.

![Trading by chat: a card shows the most you can lose before you approve](docs/images/chat-trade.png)

## What it does

- **Five ways to trade, one path to an order.** A simple ticket, a chart, a chat, rules typed in plain words, and ready-made strategies all become the same trade card.
- **No trade without a stop.** Leverage never goes above 5x.
- **Eight risk checks, run twice.** Once when the card is built and again just before the order.
- **Honest practice fills.** Orders fill against the live order book, with fees, tax and funding charged.
- **An AI guide that cannot trade.** Kisa explains and proposes. Code works out every number, and the trader approves by sliding.

## How it works

```mermaid
flowchart LR
  T["Ticket, chart, chat,<br/>rule or strategy"] --> C["Trade card<br/>size from rupee loss + stop"]
  C --> R1["8 risk checks"] --> A["Trader approves"] --> R2["Same 8 checks,<br/>fresh prices"] --> P["Paper venue"]
```

| Part | Built with |
| --- | --- |
| Web app | Next.js, TypeScript |
| Services: api, engine, worker, agent | Python, FastAPI |
| Database | Postgres, with each trader's rows locked to that trader |
| AI | Claude, with replies checked against a fixed format |

More detail: [how the parts fit together](docs/architecture.md), [the rules the code must keep](CLAUDE.md) and [design decisions](docs/adr).

## How it was built

I am Mohit Jain, and I am not a coder. I set the product idea, the rules, the user experience and the trade-offs, and I reviewed the results. Claude, Anthropic's AI, wrote the code under my direction.

That is why the project leans on written rules and automated checks: about 4,000 Python and web tests, plus test sets for the AI's answers. The rules in `CLAUDE.md` are mine to change, and a change that breaks one is meant to fail a check.

## Running it

You need Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 24 with pnpm, and Postgres 17.

```
cp .env.example .env
make install
make migrate
make dev      # the web app is on http://localhost:3000
make check    # lint, types and unit tests
```

The AI features need your own `ANTHROPIC_API_KEY`. Live prices come from public exchange feeds, so check each provider's terms before you use them.

## About this copy

- This is a cleaned copy of a private project, so it has no commit history. Internal notes and server setup are left out, and some code comments still mention those files.
- All market data in the tests is invented.
- Open-source libraries are used under their own licences; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- The code is published for reading, not reuse. See [LICENSE](LICENSE).
- Nothing here is financial advice.
