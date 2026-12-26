# How Fortitude works

How the parts fit together. `CLAUDE.md` holds the rules; this page explains how the code meets them.

## 1. In one page

Fortitude is a paper trading app. A trader practises gold, silver, oil and US-stock perps with virtual rupees, against live prices. No real order is ever sent.

- **The website** (Next.js) shows screens. It decides nothing about money.
- **The api** checks who is asking and passes trade requests on.
- **The engine** sizes trades, checks risk, fills orders and watches stops. It is the only owner of open trades.
- **The worker** runs scheduled jobs: markets, candles, news, backtests, summaries.
- **The agent process** holds the only AI key and answers the other services' AI requests.
- **Postgres** stores everything. Services share it and do not call each other, apart from two private channels described in section 3.

Three ideas explain most of the design:

1. **Rupees first.** The trader names what he can lose. Code works out the size.
2. **One path to an order.** Card, risk check, approval, risk check again, paper venue.
3. **The AI proposes and code decides.** The model has no way to place an order or supply a number that a trade uses.

## 2. The parts and where they run

```mermaid
flowchart LR
  U["Trader's browser"] -->|HTTPS| V["Website<br/>Next.js"]
  V -->|HTTPS| C["Caddy :443"]
  subgraph Box["One server"]
    C --> A["api :8000"]
    A -->|"trade bridge"| E["engine :9101"]
    A -->|"model bridge"| G["agent :8010"]
    W["worker"] -->|"model bridge"| G
    A --> D[("Postgres 17")]
    E --> D
    W --> D
    G --> D
  end
  E -->|"prices, books"| X["Venue's public feed"]
  W -->|"specs, candles, funding"| X
  W -->|"older history"| B["Binance"]
  W -->|"USD/INR"| F["ECB daily rate"]
  G --> M["Anthropic API"]
```

| Part | Code | Notes |
| --- | --- | --- |
| Website | `apps/web` | Next.js, installable as a phone app |
| api | `services/api` | FastAPI, 107 endpoints, only reachable through Caddy |
| engine | `services/engine` | Supervised loops plus a small internal HTTP server |
| worker | `services/worker` | Takes jobs from a Postgres queue |
| agent | `services/agent` | AI key holder and thesis agent |
| Shared Python | `packages/core-py` | Money, config, database scoping, audit, venue adapters, model gateway |
| Rules | `packages/rules-py` | Turns plain words into a checked rule |
| Indicators | `packages/indicators-py` | One implementation for charts and backtests |
| Schemas | `packages/schemas` | JSON Schema, which generates the TypeScript and Python types |

## 3. How a request travels

### Reading a screen

1. The browser calls `/api/v1/...` on the website's own address.
2. The website's server forwards it to the api with the session cookie. Browsers never call the api directly, so the cookie stays first-party.
3. The api finds the session, opens a transaction for that user, and Postgres returns only that user's rows.

### Changing something

- The website refuses a write unless the browser shows it came from our own site.
- It sends a shared secret, `FORTITUDE_PROXY_TOKEN`, so the api can trust the request and the visitor's address.
- Path checks in `lib/server/safe-path.ts` stop crafted addresses from reaching other endpoints.

### The two private channels

| Channel | From → to | Carries | Protected by |
| --- | --- | --- | --- |
| Trade bridge | api → engine | Cards, orders, closes, stop moves, balance, STOP | `ENGINE_BRIDGE_TOKEN`, held only by the api and engine |
| Model bridge | api, worker → agent | One question, one answer format | `MODEL_BRIDGE_TOKEN`; a fixed list of tasks, a size limit and a daily cap |

The agent process does not hold the trade token. The process that talks to the AI therefore cannot reach an order.

There is no live stream to the browser. Screens ask again on a timer while the tab is visible.

## 4. The life of a trade

```mermaid
sequenceDiagram
  participant T as Trader
  participant A as api
  participant E as engine
  participant P as Paper venue
  participant D as Postgres
  T->>A: Market, direction, stop, rupees at risk
  A->>E: Build card
  E->>E: Size it, then 8 risk checks (card_build)
  E->>D: Save card, checks and audit row
  E-->>T: Card: most you can lose, fees, margin, funding
  T->>A: Slide to approve
  A->>E: Place this card
  E->>E: Same 8 checks on fresh prices (pre_send)
  E->>P: Entry with its stop and target
  P->>P: Fill against the live order book
  P-->>E: Fill, stop confirmed
  E->>D: Order, fill, position, ledger and audit rows
  E-->>T: Position open and protected
```

1. **Card.** The trader gives a market, direction, stop and rupees at risk. Code computes size, margin, fees and forced-close price. Size rounds down; the loss shown rounds up.
2. **Approval.** The browser sends back only the card's id. The engine reads the stored card, so a changed page cannot change the trade. Cards expire, and each can be used once.
3. **Second check.** Prices may have moved, so all eight checks run again before the order goes out.
4. **Fill.** The paper venue walks the live book level by level. A buy pays the sellers' prices and a sell takes the buyers', never the midpoint.
5. **Protection.** A filled order counts as finished only when a stop covers its full size.

Order states: `proposed → checked → approved → sent → partly_filled → filled → protected`, with `rejected` or `cancelled` as the other endings. An illegal jump raises an error and is recorded.

### The eight risk checks

Every check runs every time and is saved. The trader sees one sentence, for the most important failure.

| # | Checks | Main limits |
| --- | --- | --- |
| 1 | Market is listed, open, free, and not cooling off | 30-minute pause on a market after a stop-out |
| 2 | Loss at the stop | At most 2% of budget, and at least one contract |
| 3 | Leverage | At most 5x; the forced close must be at least 3 times as far away as the stop |
| 4 | Spare margin | 20% of the account stays free |
| 5 | Price | Blocked if over 30 seconds old; an immediate order must be within 0.5% of the mark price |
| 6 | Duplicates | The same order is not placed twice |
| 7 | Loss limits | 5% a day, 15% in total, 8% a day for the account; two stop-outs end the day |
| 8 | Counts | At most 3 open positions and 5 trades a day |

Traders can tighten their limits and never loosen them. The database enforces the same ceilings.

**Entries fail closed; exits stay open.** A missing or old price blocks a new trade. Cancels, stops and closes are never blocked.

## 5. Inside the engine

These loops run side by side. If one fails, it restarts alone and the others carry on.

| Loop | How often | Does |
| --- | --- | --- |
| Prices | 2 s | Stores the latest price for each market |
| Order books | 30 s | Saves 20 levels a side for replay; kept 30 days |
| Recent candles | 1 min | Keeps the live end of charts current |
| Stop watcher | 2 s | Moves every open account forward so stops, targets and funding happen |
| Strategy signals | 5 s | Turns a run's signals into trades and exits; only while `STRATEGY_RUNS_ENABLED` is on |
| Reconciler | 10 s | Repairs drift; a position without a full stop gets one or is closed within 30 s |
| Heartbeat | 10 s | Writes the health rows that the admin page reads |

**One owner.** Open positions and stops live in the engine's memory and are saved in Postgres. After a restart the engine rebuilds them from the database before accepting new entries.

**One stuck trader does not stop the rest.** Every trade transaction takes that trader's database lock first, and there is no lock shared between traders. Waits are limited (10 s for a lock, 20 s for one trader's turn in a pass), after which that trader's session is rebuilt from the database.

**If the engine is down,** new trades are refused. STOP, closes and cancels run inside the api instead, under a per-trader database lock. After about 15 seconds the api also takes over watching stops.

### How paper fills stay honest

- Fees, 18% GST on fees, funding, margin and forced closes are charged as on the real venue.
- A stop triggers on the mark price and fills at whatever the book offers, even past the stop.
- An exit with no order book fresher than 30 seconds fills 0.5% worse than the mark price.
- If a stop and target could both fire at once, the stop wins.
- The balance is the sum of `paper_ledger`, never a stored number that is edited.

Some venue behaviours are assumptions, such as the exact forced-close formula. Each is marked `confirm=True` in `paper/behaviour.py`.

### STOP

One tap sets the kill switch, pauses strategies and agents, and cancels waiting entries and cards. It does **not** touch open positions or their stops. Closing everything is a separate action: a price preview, then a second confirmation within 60 seconds.

## 6. Where market data comes from

| Data | Source | Refreshed |
| --- | --- | --- |
| Prices and order books | Venue's public feed | 2 s and 30 s; a fill reads a fresh book |
| Contract details and listing | Venue | Hourly |
| Candles, funding | Venue | Hourly, plus recent candles each minute |
| Headlines | GDELT's public files, free | Every 15 minutes, each file once (ADR 0016) |
| Older history | Binance | Daily; labelled, never used to price a fill |
| USD/INR | ECB reference rate | Read hourly, changes daily; ₹90 is the fallback |

The markets are gold, silver, oil, Nasdaq 100, S&P 500, Nvidia, Tesla and Apple.

**The venue seam.** Only `fortitude_core/venues` may talk to a venue, and its market-data interface has no method that could place an order. Automated checks fail the build if other code tries.

**Contract names can change.** The hourly sync refuses to run when a listed symbol disappears, rather than guessing at a replacement. Look for `instrument_sync.refused` in the worker's log.

## 7. Where the AI is used

| Use | The model does | Code does |
| --- | --- | --- |
| Ask Kisa | Puts numbered facts into sentences | Chooses the facts, inserts every figure, rejects advice and predictions. A plain request for a live figure ("gold RSI", "silver price") or for all the markets ("market update", "top movers") is answered by code alone |
| Chat trade | Labels the message | Keeps only numbers he typed; the normal card and slide follow |
| Plain-words rules | Proposes conditions | Checks each one, marks anything he did not say in amber, adds the stop |
| "What happened around this move" | Picks the order of facts | Writes every sentence and cites it |
| Headlines | Labels them | Screens, stores and shows them |
| Thesis agent | Proposes a trade idea | Computes size and leverage, then checks it |

- Every reply must match a schema. After one failed retry, nothing is shown.
- Stored model text is never put back into a prompt.
- Spending is capped at ₹50 per trader per day.
- Larger tasks go to a Claude Sonnet model and smaller ones to Haiku, set in config.

**Kisa** is the guide character in the app. It explains and points; it cannot trade.

## 8. Strategies, rules and backtests

- **Marketplace.** The worker's strategy desk tests each strategy on past candles and moves it through Candidate, Paper, Listed, Watch and Retired.
- **A beta switch.** `DESK_BETA_SKIP_GATE` can list strategies on their backtest alone, without the robustness gate or the 14-day paper stage. Their cards then say "Backtested only, not yet quality-checked".
- **Plain-words rules.** The trader types a rule, confirms the read-back and asks for a backtest. Saving always re-reads his own words.
- **Backtests.** A signal at one bar's close fills at the next bar's open, with fees, funding and slippage. If a stop and target fall in the same bar, the stop wins.

### How a switched-on run trades

Runs only while `STRATEGY_RUNS_ENABLED` is on. The reasons are in ADR 0015.

```mermaid
flowchart LR
  C["Candle closes"] --> W["Worker decides<br/>with the backtest's logic"]
  W --> S[("strategy_signals")]
  S --> E["Engine loop"]
  E -->|"Place trades for me"| M["Card, 8 checks,<br/>signed mandate"]
  E -->|"Ask me each time"| T["Alert, card,<br/>8 checks, slide"]
  M --> P["8 checks again,<br/>paper venue"]
  T --> P
```

1. **Switch-on.** The trader picks "Ask me each time" (preselected) or "Place trades for me". The choice goes into the signed mandate.
2. **Deciding.** Each minute the worker judges candles that have closed. The first trade needs a fresh signal, not a condition that was already true. The worker only writes a row.
3. **Entering.** The engine builds the card through the same trade service as a manual trade. The stricter of the run's and the account's limits applies.
4. **Asking.** A signal waits 60 minutes on daily strategies and 10 on faster ones. One raised in quiet hours waits until 09:00 IST (Assumption). The card is priced when he opens it.
5. **Exiting.** The strategy's own exit rule closes the trade and sends an alert, even if the run is paused, switched off or expired, or STOP is on.

- **Late entries are skipped** and logged, after the same 60 or 10 minutes (Assumption). Exits are never too late.
- **Expired runs** stop entering after their end date.
- **One owner per market.** A run and a manual trade cannot hold the same market together. The market is given back once nothing is open or waiting on it.
- **Refused at switch-on:** US-stock markets on daily bars, and strategies that buy at the close. They would only ever enter while the market is shut.
- **Turning the setting off stops strategy exits too.** Stops and targets stay.

| Call | Does |
| --- | --- |
| `POST /v1/runs/{id}/pause` | Stops new entries |
| `POST /v1/runs/{id}/resume` | Starts them again; refused while STOP is on |
| `POST /v1/runs/{id}/switch-off` | Ends the run; allowed at any time |
| `POST /v1/signals/{id}/card` | Builds the card for a waiting signal at the live price |

## 9. The database

About 90 tables, defined as plain SQL in `db/migrations/sql`.

| Group | Main tables |
| --- | --- |
| People and access | `users`, `sessions`, `access_requests`, `consents`, `user_preferences` |
| Trading | `trade_cards`, `risk_checks`, `orders`, `order_transitions`, `brackets`, `fills`, `positions` |
| Money | `paper_accounts`, `paper_ledger`, `funding_charges`, `fx_rates` |
| Safety | `risk_limits`, `kill_switches`, `guard_state`, `stop_receipts` |
| Markets | `instruments`, `prices_latest`, `orderbook_snapshots`, `series`, `candles`, `funding_rates` |
| Strategies and rules | `strategy_catalogue`, `strategy_versions`, `backtests`, `rule_drafts`, `strategy_runs`, `strategy_run_state`, `strategy_signals` |
| News and research | `news_items`, `calendar_events`, `research_answers`, `event_reactions` |
| Agent and AI | `agents`, `mandates`, `agent_runs`, `ai_calls`, `ai_costs` |
| Records | `audit_events`, `access_log`, `events`, `jobs`, `service_heartbeats` |

**Each trader sees only their own rows.** Row-level security is forced on every table except the migration tool's own version table.

| Database login | Used by |
| --- | --- |
| `fortitude_app` | api, for the signed-in trader; worker, for some jobs |
| `fortitude_admin` | api, for admin screens |
| `fortitude_system` | engine, worker, the api's trade writes, the agent's cost record |
| `fortitude_agent` | agent |
| `fortitude_migrator` | Migrations only |

**Money.** Rupees are whole paise. Dollar prices are exact decimals. Floating-point numbers are banned in money code by an automated check.

**Audit.** `audit_events` and `access_log` accept new rows only. Each audit row is written in the same transaction as the change it describes.

## 10. Scheduled work

The worker queues jobs in Postgres, so a restart neither loses nor repeats them. Failures retry with growing delays, then stop where an admin can see them.

| When (IST) | Job |
| --- | --- |
| Every minute | Judge switched-on runs (`strategy_signals`, on its own queue; only while the setting is on) |
| Every 15 min | Fetch headlines |
| Hourly | Contract details, candles, funding, USD/INR, research answers |
| 07:00 | Send alerts held overnight |
| Every 30 seconds, while `STRATEGY_RUNS_ENABLED` is on | Push what a strategy or rule asked or closed |
| 07:30 | Market scan |
| 08:30 and 09:00 | Company filings; the desk's daily paper-stage check |
| 09:30 | Backup price history |
| 20:00 | Daily summary |
| Monday morning | Strategy ideas, then a full strategy re-check |

## 11. Known limits

- **Prices are polled every 2 seconds,** so a very brief spike between readings can be missed.
- **Resting limit orders** ignore queue position. They fill only when the market crosses them.
- **Forced closes** fill at the calculated price, which is slightly generous.
- **The thesis agent** is built and tested but switched off: it proposes nothing until a risk gate is connected.

## 12. Where to look in the code

| To change | Start at |
| --- | --- |
| Trade sizing and card figures | `services/engine/fortitude_engine/risk/cardbuild.py` |
| Risk checks | `services/engine/fortitude_engine/risk/checks.py` |
| When a strategy or rule fires | `services/worker/fortitude_worker/lab/signals.py`, `jobs/signals.py` |
| How a run's signal becomes a trade | `services/engine/fortitude_engine/trading/strategy_runs.py` |
| Pausing or ending a run | `services/api/fortitude_api/runs.py` |
| Order states | `services/engine/fortitude_engine/orders/` |
| Fills, fees, funding | `services/engine/fortitude_engine/paper/` |
| Everything the api asks the engine for | `services/engine/fortitude_engine/trading/service.py` |
| Markets the app lists | `packages/core-py/fortitude_core/instruments.py` |
| Sign-in | `services/api/fortitude_api/auth.py` |
| Kisa's answers | `services/api/fortitude_api/kisa/` |
| Scheduled jobs | `services/worker/fortitude_worker/jobs/registry.py` |
| Website to api | `apps/web/lib/server/upstream.ts` |
| Reasons behind decisions | `docs/adr/` |
