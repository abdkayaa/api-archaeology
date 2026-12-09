# Where it was used

Three real projects. Hosts, endpoint names, selectors,
credentials and customer data are removed. What remains is the shape of the
problem and the mechanics that made it hold.

## 1. Stock sync from a storefront's internal API

**Problem shape.** A storefront had no documented API, and stock had to be read
on a schedule. Scraping the rendered pages was the obvious first route and the
fragile one.

**What I did.**

- Captured the frontend session and found the JSON product endpoint the page
  itself used.
- Read that endpoint directly instead of parsing HTML.
- Ran requests concurrently with `curl_multi`, and stored each pass in SQLite.
- Kept a pass resumable: the last completed record survives an interruption, and
  a later run continues from there.
- The last full pass covered ≈9.8k SKUs and ≈1.6M units.

**Why it held.** The response shape was far more stable than the markup, and
the local store decoupled reading from reporting. A failed pass could be
inspected without re-running the whole sync.

**What I would change.** I would write a fixture test for the response shape
before the first live run, and hash the field set so a silent schema change
stops the job instead of writing empty quantities.

## 2. Appointment slot monitor

**Problem shape.** Appointment slots were released in batches and disappeared
within minutes. Refreshing by hand was the only option, and it did not scale
past one person watching one screen.

**What I did.**

- Used HAR analysis to separate the flow into login, slot scan, one-time code,
  calendar navigation and selection.
- Kept the one-time code step explicit instead of storing a credential.
- Polled the slot endpoint and navigated the calendar from the response.

**Why it held.** Each step had its own request and its own failure mode. When
the session expired, the job failed at login instead of scanning with a dead
session.

**What I would change.** I would add a hard request budget and a read-back after
selection from the start. A timeout after a write is not proof that the write
did not happen.

## 3. Price and availability monitor for a retail page

**Problem shape.** A retail page changed price and availability during drops.
Manual refresh was too slow, and the rendered page was a poor source of truth.

**What I did.**

- Drove a real browser session with Playwright.
- Used HAR analysis to find the JSON endpoint behind the rendered product page.
- Read price and availability from that endpoint instead of the page.
- Alerted when the watched values changed.

**Why it held.** The monitor watched the data field rather than the pixels, so
layout and copy changes did not produce false alerts. The browser session
handled the parts that genuinely required a signed-in page.

**What I would change.** I would put a bucket and a stop condition in front of
the poll from day one: sustained throttling is a signal to back off, not a
puzzle to route around.

## What is not shown

- Which sites these were, and what they sold.
- Endpoint paths, parameter names and selectors.
- Session bootstrap details, header ordering and timing profiles.
- Any customer, order or account record.
