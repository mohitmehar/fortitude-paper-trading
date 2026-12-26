-- Alerts, the analytics event stream, the audit tables, the AI ledger and the
-- job queue. Handover 5.2 ("Alerts and notifications", "Analytics, audit and
-- AI"), N1–N3, Z2, Y2, Y3, H1–H4.

-- ---------------------------------------------------------------------------
-- alerts (N1, N2)
-- ---------------------------------------------------------------------------
--
-- The inherited table of this name is in `archive`: every alert hung off a
-- `signals` row. Fortitude's hang off nothing — a stop went missing, a key was
-- revoked, the daily loss limit was reached — and they carry the two fields
-- the notifier needs to decide whether to wake him.

create table alerts (
  id                  uuid primary key default gen_random_uuid(),
  user_id             uuid not null references users (id) on delete cascade,

  kind                text not null,
  severity            text not null default 'normal' check (severity in ('critical', 'normal')),
  -- N2. Quiet hours are his, and a stop that is not resting is not a matter of
  -- preference. Separate from `severity` because the two are not the same
  -- judgement and conflating them is how someone sleeps through a problem.
  ignores_quiet_hours boolean not null default false,

  title               text not null,
  body                text not null default '',
  deep_link           text,
  payload             jsonb not null default '{}'::jsonb,

  created_at          timestamptz not null default now(),
  push_sent_at        timestamptz,
  whatsapp_sent_at    timestamptz,
  read_at             timestamptz,

  constraint alerts_critical_ignores_quiet_hours
    check (severity <> 'critical' or ignores_quiet_hours)
);

create index alerts_user_idx on alerts (user_id, created_at desc);
create index alerts_unread_idx on alerts (user_id) where read_at is null;

comment on constraint alerts_critical_ignores_quiet_hours on alerts is
  'N2. A critical alert is by definition one that ignores quiet hours, so the '
  'two cannot be set inconsistently.';

create table push_subscriptions (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references users (id) on delete cascade,

  -- The browser's own endpoint URL, unique because re-subscribing on the same
  -- device returns the same one and we must not send twice.
  endpoint   text not null unique,
  p256dh     text not null,
  auth       text not null,
  user_agent text,

  created_at timestamptz not null default now(),
  last_ok_at timestamptz,
  -- Dropped after repeated failures: a dead subscription that is retried for
  -- ever is how a notifier falls behind on the ones that work.
  fail_count integer not null default 0 check (fail_count >= 0)
);

create index push_subscriptions_user_idx on push_subscriptions (user_id);

create table whatsapp_links (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null references users (id) on delete cascade,
  phone_e164     text not null,

  status         text not null default 'pending'
                   check (status in ('pending', 'linked', 'unlinked')),
  -- HMAC of the linking code under OTP_PEPPER. The code itself is never
  -- stored (R9).
  link_code_hash bytea,
  linked_at      timestamptz,
  unlinked_at    timestamptz,
  created_at     timestamptz not null default now()
);

create unique index whatsapp_links_one_per_user on whatsapp_links (user_id)
  where status in ('pending', 'linked');

comment on table whatsapp_links is
  'G12, R15. WhatsApp carries alerts and the STOP word. An approval, a mandate '
  'change or a key never arrives this way and is refused if it does.';

create table feedback (
  id         uuid primary key default gen_random_uuid(),
  user_id    uuid not null references users (id) on delete cascade,
  screen_id  text not null,
  text       text not null,
  created_at timestamptz not null default now()
);

create index feedback_user_idx on feedback (user_id, created_at desc);

-- ---------------------------------------------------------------------------
-- events (Z2)
-- ---------------------------------------------------------------------------

-- Insert-only, and the whole bake-off readout is one GROUP BY over it. The
-- three columns that make that work are `mode` (which of the ways in),
-- `starting_point` (the G5 path he came through) and `stated_preference` (what
-- he said he wanted when he arrived), copied from user_preferences by the
-- writer so a later change of mind does not rewrite history.
create table events (
  id                bigint generated always as identity primary key,
  user_id           uuid not null references users (id) on delete cascade,
  ts                timestamptz not null default now(),

  name              text not null check (length(trim(name)) > 0),
  mode              text not null default 'none' check (
                      mode in ('manual', 'chart', 'strategy', 'rules', 'agent',
                               'link_image', 'news', 'none')
                    ),
  starting_point    text check (
                      starting_point in ('charts', 'news', 'research', 'link',
                                         'strategy', 'other')
                    ),
  stated_preference text[] not null default '{}',

  session_id        uuid,
  screen_id         text,
  props             jsonb not null default '{}'::jsonb
);

create index events_readout_idx on events (mode, starting_point, ts);
create index events_user_idx on events (user_id, ts desc);
create index events_name_idx on events (name, ts desc);

-- ---------------------------------------------------------------------------
-- audit_events — altered, not recreated
-- ---------------------------------------------------------------------------
--
-- The inherited table is the same idea and already append-only. What changes:
-- it gains the user whose data was touched (it only had the actor), the actor
-- becomes a kind plus a free-form id so that `engine` and `signer` can be
-- actors as well as people, and the three hash-chain columns arrive now and
-- are filled by Y2.

alter table audit_events rename column occurred_at to ts;
alter table audit_events rename column event_type to action;
alter table audit_events rename column subject_type to subject_kind;
alter table audit_events rename column detail to inputs;

alter table audit_events add column user_id uuid references users (id) on delete cascade;

alter table audit_events add column actor_kind text not null default 'system';
alter table audit_events
  add constraint audit_events_actor_kind_known
  check (actor_kind in ('user', 'system', 'agent', 'admin', 'signer'));

-- The actor is no longer always a user: most rows are written by the engine or
-- the signer. So the foreign key goes and the column becomes text.
alter table audit_events drop constraint audit_events_actor_id_fkey;
alter table audit_events alter column actor_id type text using actor_id::text;

alter table audit_events add column payload_hash bytea;
alter table audit_events add column prev_hash bytea;
alter table audit_events add column hash bytea;

create index audit_events_user_idx on audit_events (user_id, ts desc);
create index audit_events_subject_idx on audit_events (subject_kind, subject_id, ts desc);

comment on column audit_events.payload_hash is
  'sha256 of the canonical payload. prev_hash and hash stay null until Y2 '
  'builds the N-phase hash chain over them (6.6).';

comment on column audit_events.action is
  'A closed set in code (fortitude_core.audit.AuditAction), not a CHECK: 6.6 '
  'says a new action is added in code review, and a CHECK would make it a '
  'migration without making it any safer.';

-- ---------------------------------------------------------------------------
-- access_log — altered, not recreated
-- ---------------------------------------------------------------------------

alter table access_log rename column occurred_at to ts;
alter table access_log rename column owner_id to user_id;
alter table access_log rename column resource_type to resource_kind;
alter table access_log rename column reason to purpose;

alter table access_log drop constraint access_log_reader_id_fkey;
alter table access_log rename column reader_id to accessor_id;
alter table access_log alter column accessor_id type text using accessor_id::text;

alter table access_log add column accessor_kind text not null default 'system';
alter table access_log
  add constraint access_log_accessor_kind_known
  check (accessor_kind in ('user', 'support', 'admin', 'signer', 'system'));

-- Not every resource is identified by a uuid: an order is identified by its
-- client_order_id, which is text.
alter table access_log alter column resource_id type text using resource_id::text;

-- S32 shows him this list. A row can be hidden only for a resource that is not
-- his to see, which is rare and deliberate.
alter table access_log add column visible_to_user boolean not null default true;

create index access_log_user_visible_idx on access_log (user_id, ts desc)
  where visible_to_user;

-- ---------------------------------------------------------------------------
-- Append-only, re-pointed at app.block_mutation
-- ---------------------------------------------------------------------------
--
-- The inherited triggers cover UPDATE and DELETE. TRUNCATE is neither, and a
-- table that cannot be updated but can be emptied in one statement is not
-- append-only. Both tables get a statement-level TRUNCATE trigger, and all of
-- them now use the one function in `app` so there is a single place to read.

drop trigger audit_events_no_update on audit_events;
drop trigger audit_events_no_delete on audit_events;
drop trigger access_log_no_update on access_log;
drop trigger access_log_no_delete on access_log;
drop function forbid_mutation();

create trigger audit_events_no_change
  before update or delete on audit_events
  for each row execute function app.block_mutation();
create trigger audit_events_no_truncate
  before truncate on audit_events
  for each statement execute function app.block_mutation();

create trigger access_log_no_change
  before update or delete on access_log
  for each row execute function app.block_mutation();
create trigger access_log_no_truncate
  before truncate on access_log
  for each statement execute function app.block_mutation();

-- ---------------------------------------------------------------------------
-- ai_calls and ai_costs (H1, H3)
-- ---------------------------------------------------------------------------

create table ai_calls (
  id                uuid primary key default gen_random_uuid(),
  -- Null for a call with no user behind it: an eval, or a catalogue readback.
  user_id           uuid references users (id) on delete cascade,
  ts                timestamptz not null default now(),

  task              text not null,
  prompt_version    text not null,
  model             text not null,
  tier              text not null check (tier in ('large', 'small')),

  input_tokens      integer not null default 0 check (input_tokens >= 0),
  output_tokens     integer not null default 0 check (output_tokens >= 0),
  cache_read_tokens integer not null default 0 check (cache_read_tokens >= 0),

  cost_usd          numeric(38, 18) not null default 0,
  -- R10. The rupee figure the cap is enforced against, in integer paise.
  cost_paise        bigint not null default 0 check (cost_paise >= 0),
  latency_ms        integer,

  outcome           text not null check (
                      outcome in ('ok', 'abstain', 'invalid', 'error', 'capped')
                    ),
  schema_name       text,
  request_digest    bytea,

  -- R4b. Kept for audit and nothing else. No prompt builder may read this
  -- column; import-linter forbids the prompt modules from importing the
  -- repository that does.
  output            jsonb
);

create index ai_calls_user_idx on ai_calls (user_id, ts desc);
create index ai_calls_task_idx on ai_calls (task, ts desc);

comment on column ai_calls.output is
  'R4. Audit only. Feeding stored model output back into a prompt is how a '
  'poisoned answer becomes a standing instruction, so prompts take '
  'code-computed facts and the current input only.';

alter table agent_runs add constraint agent_runs_ai_call_fk
  foreign key (ai_call_id) references ai_calls (id) on delete set null;

create table ai_costs (
  user_id    uuid not null references users (id) on delete cascade,
  -- R11: the UTC trading day, so the cap resets at 05:30 IST with everything
  -- else.
  day        date not null,
  cost_paise bigint not null default 0 check (cost_paise >= 0),
  calls      integer not null default 0 check (calls >= 0),

  primary key (user_id, day)
);

comment on table ai_costs is
  'H3. Upserted by the model gateway after every call. Past '
  'AI_DAILY_COST_CAP_PAISE (₹50) explanations drop to the small model and an '
  'agent task abstains, which pauses the agent and raises an alert.';

-- ---------------------------------------------------------------------------
-- Evals (H4) — reference
-- ---------------------------------------------------------------------------

-- The "eval suites registry" handover 5.4 asks the seed revision for. The bar
-- lives here rather than only in evals.yml so that one place decides what
-- passing means, while `eval_runs.bar` keeps the bar each run was actually
-- graded against — raising the bar must not silently re-grade yesterday.
create table eval_suites (
  suite       text primary key,
  bar         numeric(38, 18) not null check (bar >= 0 and bar <= 1),
  -- A suite registered with no cases yet is inactive and skipped with a
  -- reason, which is not the same as passing.
  active      boolean not null default false,
  description text not null default ''
);

create table eval_cases (
  id       uuid primary key default gen_random_uuid(),
  suite    text not null,
  case_key text not null,
  input    jsonb not null,
  expected jsonb not null,
  tags     text[] not null default '{}',
  active   boolean not null default true,

  unique (suite, case_key)
);

create table eval_runs (
  id             uuid primary key default gen_random_uuid(),
  suite          text not null,
  git_sha        text not null,
  model          text not null,
  prompt_version text not null,

  started_at     timestamptz not null default now(),
  finished_at    timestamptz,
  total          integer not null default 0 check (total >= 0),
  passed         integer not null default 0 check (passed >= 0),
  pass_rate      numeric(38, 18),
  -- The bar this suite had to clear. Stored per run, because raising the bar
  -- must not silently re-grade yesterday's result.
  bar            numeric(38, 18),
  details        jsonb not null default '{}'::jsonb,

  constraint eval_runs_passed_within_total check (passed <= total)
);

create index eval_runs_suite_idx on eval_runs (suite, started_at desc);

-- ---------------------------------------------------------------------------
-- jobs (F8)
-- ---------------------------------------------------------------------------

-- Our own queue in Postgres rather than Redis or procrastinate (handover 13.1):
-- one datastore, RLS covers it like everything else, and a job is visible to
-- the same `select` that shows the row it is about.
create table jobs (
  id           bigint generated always as identity primary key,
  queue        text not null,
  kind         text not null,
  payload      jsonb not null default '{}'::jsonb,
  user_id      uuid references users (id) on delete cascade,

  run_at       timestamptz not null default now(),
  priority     smallint not null default 0,
  attempts     integer not null default 0 check (attempts >= 0),
  max_attempts integer not null default 5 check (max_attempts >= 1),

  status       text not null default 'queued' check (
                 status in ('queued', 'running', 'done', 'failed', 'dead')
               ),
  locked_by    text,
  locked_at    timestamptz,
  last_error   text,

  -- Null is not unique in Postgres, so a job with no dedupe key never
  -- collides, and one with a key can only be enqueued once.
  dedupe_key   text unique,

  created_at   timestamptz not null default now(),
  finished_at  timestamptz
);

-- The claim query is `where queue = any(…) and status = 'queued' and run_at <=
-- now() order by priority desc, run_at for update skip locked`, so the index
-- is in that order.
create index jobs_claim_idx on jobs (queue, status, run_at, priority);
create index jobs_user_idx on jobs (user_id) where user_id is not null;
