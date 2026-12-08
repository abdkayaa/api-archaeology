# Method

The goal is not "call the endpoint once". It is a client that still behaves
correctly after the API changes, the session expires, the network stalls and
the job runs twice.

## Phase 0 — Boundary

Write down what the job is allowed to do before touching a capture:

- which account it uses (mine, or an account the owner issued for this work);
- which reads and writes are in scope;
- what must never be stored (credentials, personal data, payment payloads);
- the stop conditions: request budget, time budget, failure budget.

If the boundary cannot be stated in one paragraph, the integration is not
ready to be built.

## Phase 1 — Capture

One flow at a time, in a clean browser profile, with the network panel open.

- Record the intent ("add one item to the cart"), not just the clicks.
- Capture the failure path too: expired session, empty result, validation
  error. Half the contract lives there.
- Export HAR after the flow. Do not hand-edit it; re-capture instead.
- Mark which requests are page chrome and which are product API. A modern web
  app routinely mixes three or four backends behind one origin.

Exit criterion: a HAR where every request can be assigned to a step of the
flow, and no request is unexplained.

## Phase 2 — Model

Run the capture through `harvest` and turn the table into a model:

| Question | What to record |
| --- | --- |
| Identity | Which ids are numeric, UUID, opaque base64, slug; which are stable across sessions |
| Auth | Where the token comes from, how long it lives, which header carries it |
| Pagination | Offset, cursor, page token, `Link` header, or "returns everything" |
| Shape | Top-level response keys, envelope vs bare array, error envelope |
| Write semantics | Required idempotency key, optimistic concurrency field, validation errors |
| Ordering | Whether list order is guaranteed, and by what |

Draw the identity graph before writing code. Most breakage comes from treating
an opaque id as an integer because it looked like one in the sample.

```mermaid
flowchart LR
  S["session"] --> U["user"]
  U --> O["orders"]
  O --> L["line items"]
  L --> P["products"]
  P --> V["variants"]
  V --> I["inventory"]
```

## Phase 3 — Contract

Freeze what you learned into fixtures and assertions.

- Save 3–5 responses per endpoint: normal, empty, error, and one with an
  optional field missing.
- Write a schema from the observed field set, then test the parser against all
  fixtures. Fail on unknown *required* fields, tolerate unknown optional ones.
- Name the invariants: total count decreases when an item is deleted, a cursor
  never repeats, a price is never negative, a state transition only moves
  forward.
- Keep one "canary" fixture and hash its sorted field set. That hash is the
  drift detector.

Exit criterion: the parser is tested without a network connection.

## Phase 4 — Client

The transport is the easy part. The policy is the product.

| Failure | Policy |
| --- | --- |
| 429 with `Retry-After` | Sleep exactly that long, capped; do not add jitter on top |
| 429 without `Retry-After` | Exponential backoff with full jitter; after N attempts, stop |
| 5xx on a read | Retry with jitter; after N attempts, fail the item, not the job |
| 5xx on a write | Retry only with an idempotency key; otherwise reconcile by reading |
| Timeout / connection reset | Same as 5xx, and only for idempotent operations |
| 401 mid-job | Refresh once, replay the request, then stop and surface the error |
| Schema mismatch | Stop the job; do not write partial data from an unknown shape |

Operational rules:

- One token bucket per host, shared by every worker.
- A request budget counts attempts, not successes.
- Checkpoint after each page; a resumed job must not re-emit completed writes.
- Log endpoint, status, attempt and latency. Never log headers or bodies.
- A run that hits the budget exits non-zero and says what it covered.

## Phase 5 — Drift watch

- Run the canary fixture against the live endpoint on a schedule.
- Compare the sorted field-set hash and the status of each required field.
- Alert on: new required field, removed field, type change, error envelope
  change, auth scheme change.
- Version the client against the fixture set, not against a date.

When drift fires, re-capture the flow and return to Phase 2. Do not patch the
parser by guessing from a stack trace.

## Stop conditions

A job stops when any of these is true:

- request budget spent;
- wall-clock budget spent;
- 3 consecutive failures on the same endpoint;
- a 403 or a login wall appears (the boundary changed);
- a response contains data outside the agreed scope;
- the schema hash no longer matches the fixture.

Stopping is a feature. The alternative is a client that keeps going after the
contract has already broken.

## Signals that the design is wrong

- A write is retried without an idempotency key.
- Success is inferred from HTTP 200 while the body carries `{"ok": false}`.
- The pagination loop trusts the server to terminate.
- Credentials are pasted into a config file instead of read from the
  environment or a secret store.
- The only test is a live call.
- Backoff is a fixed sleep because "it worked on my machine".
