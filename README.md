# api-archaeology

Method notes and a small toolkit for mapping undocumented HTTP APIs from a HAR
capture. Built from test scenarios where the only documentation was the network tab.

Most integrations start with a spec. The interesting ones start with a capture:
you perform the flow once, in a browser you control, then reconstruct the
contract from what actually went over the wire.

```sh
python -m harvest capture.har --md report.md --json endpoints.json
```

Python 3.11+. No dependencies. The tool reads a file; it does not authenticate,
crawl or evade anything.

## What the tool does

- Groups requests into endpoints by method, host and a templated path, so
  `/v1/products/1` and `/v1/products/2` become one row.
- Collapses UUIDs, numeric ids, hex hashes and emails into `{uuid}`, `{id}`,
  `{hash}`, `{email}`.
- Detects the auth shape per endpoint (`bearer`, `basic`, `cookie`, `api-key`)
  and flags credentials that travel in the query string.
- Records header names, query keys, request-body keys and top-level response
  keys — **never values**.
- Emits Markdown for reading and JSON for diffing.

Sample output from [`examples/sample.har`](examples/sample.har):

```markdown
| Method | Host | Path | Calls | Status | Auth | Response keys |
| --- | --- | --- | ---: | --- | --- | --- |
| POST | api.example.com | `/v1/cart/items` | 1 | 201×1 | bearer | `id`, `quantity` |
| GET | api.example.com | `/v1/me` | 1 | 200×1 | cookie | `email`, `id` |
| GET | api.example.com | `/v1/orders/{uuid}` | 1 | 200×1 | bearer | `id`, `status` |
| GET | api.example.com | `/v1/products` | 1 | 200×1 | bearer | `items`, `next`, `total` |
| GET | api.example.com | `/v1/products/{id}` | 2 | 200×1, 404×1 | bearer | `error`, `id`, `title`, `variants` |
```

The client half lives in `harvest/runner.py`: per-host token bucket, retries
with full jitter, `Retry-After`, idempotency-aware retry and a request budget
that stops a runaway job.

## The loop

```mermaid
flowchart LR
  A["Capture<br/>one real flow"] --> B["Model<br/>endpoints · auth · pagination"]
  B --> C["Contract<br/>fixtures · schema · invariants"]
  C --> D["Client<br/>limits · retries · checkpoints"]
  D --> E["Drift watch<br/>schema hash · canary"]
  E --> B
```

## Scenarios

Three test scenarios, with the interesting parts kept and the identity
removed. Full write-ups: [`docs/scenarios.md`](docs/scenarios.md).

| Context | Constraint | Outcome |
| --- | --- | --- |
| Stock sync for a storefront | No documented API; the rendered pages were fragile | Read the storefront's own JSON endpoint; 9.8k-SKU resumable passes; SQLite store |
| Slot monitor for a booking portal | Slots appear in batches; manual refresh loses them | HAR-mapped login / scan / OTP / calendar / selection, each with its own failure mode |
| Price and availability monitor | Rendered page was slow and noisy; session required | Read the JSON endpoint behind the page, diff the fields, alert only on a transition |

## Rules that survived contact

1. **Capture once, replay offline.** Develop against fixtures, not production.
2. **Values never enter the repo.** Redact at parse time; a report is safe to
   paste into an issue by construction.
3. **Pagination is a contract.** Know whether the cursor is opaque, monotonic or
   time-based, and detect loops instead of trusting the server.
4. **Retries need idempotency.** Never retry a write without a client-generated
   key; a 502 does not mean the write did not happen.
5. **Budget everything.** Requests, wall-clock time and consecutive failures.
   A job that cannot stop by itself is a job you cannot leave.
6. **Drift is the default.** Hash the response field set; alert when it changes;
   keep a fixture from the day the integration was written.
7. **429 is information.** Back off, honour `Retry-After`, and treat sustained
   throttling as a design problem rather than an obstacle to route around.

## What is deliberately absent

| Withheld | Why |
| --- | --- |
| Target names, hostnames, endpoint names | Not mine to publish; the method is the reusable part |
| Credentials, cookies, tokens, signing keys | Never captured into this repository |
| Selectors, fingerprints, timing profiles | Implementation detail tied to a specific target |
| Customer or user records | Out of scope from the first line of code |

## Tests

```sh
python -m unittest discover -s tests -v
```

Covers path templating, grouping, auth detection, value-free output, retry
policy, `Retry-After`, idempotency and the request budget.

## Layout

```text
harvest/
  har.py       # HAR → endpoint model (values dropped)
  report.py    # Markdown + JSON renderers
  runner.py    # throttled, retrying stdlib HTTP client
  cli.py       # python -m harvest
docs/
  method.md    # the five phases, stop conditions, failure policy
  scenarios.md
examples/
  sample.har
tests/
```

MIT.
