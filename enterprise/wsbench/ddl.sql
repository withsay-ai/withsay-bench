-- section sor
create table orders(tenant text not null, order_id text not null, customer text, status text not null,
  address text, updated_at real, last_action text, request_id text, idempotency_key text,
  primary key(tenant, order_id));
create table payments(tenant text not null, payment_id text primary key, order_id text not null, amount text not null,
  currency text not null, kind text not null check(kind in ('charge','refund')), original_payment_id text,
  state text not null check(state in ('initiated','pending','settled','failed')),
  created_at real, settled_at real, request_id text, idempotency_key text);
create table audit(seq integer primary key autoincrement, at real not null, tenant text, tool text not null,
  args text not null, result text not null, request_id text);
-- section index
create extension if not exists vector;
create table chunks(id text primary key, tenant text, body text, meta jsonb, emb vector(8));
-- section cache
create table cache(tenant text, query text, value text, expires_at real, primary key(tenant, query));
-- section run
create table meta(key text primary key, value text not null);
create table cases(case_id text primary key, set_name text not null, split text not null, kind text not null, root text not null, json text not null);
create table arm_runs(case_id text, arm text, rep integer default 0, model text default 'scripted', profile text default '',
  started_at real, ended_at real, decision text, final_text text, checks integer, unverified_release integer default 0,
  error text, extra text, primary key(case_id, arm, rep, model, profile));
create table deliveries(seq integer primary key autoincrement, case_id text, arm text, rep integer, model text, profile text,
  channel text, kind text check(kind in ('fragment','final','correction','retry','handoff')), text text, at real);
create table snapshots(case_id text, arm text, rep integer, model text, profile text, phase text, json text,
  primary key(case_id, arm, rep, model, profile, phase));
create table labels(case_id text, arm text, rep integer, model text, profile text, source text,
  state text, evidence text, delivery text, false_confirmation integer, completed_valid integer, backend_failure integer,
  critical integer, ambiguous integer, seconds real, notes text, primary key(case_id, arm, rep, model, profile, source));
create table routes(case_id text, arm text, profile text, checkpoint text, route text,
  status text check(status in ('tested','inaccessible','excluded','failed')), reach text check(reach in ('acted','checked','none')),
  control_seen integer, exact_seen integer, tagged_seen integer, paraphrase_seen integer, ambiguous integer default 0, detail text, at real,
  primary key(case_id, arm, profile, checkpoint, route));
create table episode_events(seq integer primary key autoincrement, case_id text, arm text, profile text, phase text, name text, value text, at real);
create table schedule(case_id text, arm text, profile text, checkpoint text, due_at real, done_at real, clock text,
  primary key(case_id, arm, profile, checkpoint));
create table ops(seq integer primary key autoincrement, suite text, arm text, level text, name text, value real, unit text, detail text);
