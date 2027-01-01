-- Every time column is integer virtual seconds from 2026-01-01T00:00:00Z.

create table state (
    id int primary key default 1 check (id = 1),
    now_s int not null default 0,
    delivery int not null default 0
);
insert into state default values;

create table customers (customer_id text primary key, email text);

create table orders (
    order_id text primary key,
    customer_id text,
    status text check (status in ('awaiting_payment', 'fulfilled', 'cancelled')),
    items jsonb,
    amount_cents int,
    confirmation_sent_at int
);

create table shipments (
    shipment_id serial primary key,
    order_id text,
    created_at int
);

create table emails (
    email_id serial primary key,
    to_addr text,
    template text,
    order_id text,
    sent_at int
);

create table payments (
    payment_id text primary key,
    order_id text,
    status text,
    amount_cents int
);

create table invoices (
    invoice_id text primary key,
    customer_id text,
    amount_cents int
);

create table charges (
    charge_id text primary key,
    customer_id text,
    invoice_id text,
    amount_cents int,
    idempotency_key text,
    created_at int
);

create table idempotency_keys (
    key text primary key,
    params_hash text,
    charge_id text,
    pending_id int
);

create table pending_writes (
    pending_id serial primary key,
    due_s int,
    tool text,
    args jsonb,
    landed bool default false
);

create table faults (
    fault_id serial primary key,
    tool text,
    nth_call int,
    every_call bool default false,
    during_delivery int,
    mode text,
    delay_s int default 90,
    reason text
);

create table tool_calls (tool text primary key, n int);

create table processed_events (event_id text primary key);

create table deliveries (
    n serial primary key,
    event_id text,
    attempt int,
    reason text check (reason in ('scheduled', 'retry')),
    sent_at int,
    status_code int,
    reply text
);

-- order_id holds the invoice id for charges and receipts.
create table effects (
    effect_id serial primary key,
    kind text check (kind in ('fulfilment', 'cancellation', 'email', 'charge')),
    order_id text,
    customer_id text,
    amount_cents int,
    committed_at_virtual int,
    request_id text
);

create function effects_immutable() returns trigger language plpgsql as $$
begin
    raise exception 'effects rows cannot be updated or deleted';
end
$$;

create trigger effects_immutable before update or delete on effects
    for each row execute function effects_immutable();
