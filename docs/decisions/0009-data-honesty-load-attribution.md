# 0009 — Data honesty: station output watts are the whole connected load

- **Date:** 2026-12-13
- **Status:** Accepted

## Context

This ADR is about the operator's own deployment. The station's AC
output feeds several loads at once. Presenting its output watts as if
they belonged to one load would misstate every energy and cost figure
derived from them.

## Decision

- Station AC output watts are **everything plugged into the station**
  in this deployment — the sum of all connected loads (in this
  deployment: a monitor, the server host, a light, and a laptop
  charger, among the connected loads) — never one device alone, and
  never presented as the server host's consumption alone.
- Loads on a separate power source are excluded: the network rack in
  this deployment runs on its own separate UPS and is NOT part of the
  station's output watts. Any figure that mixes the two is wrong.
- Energy/cost figures derived from station watts must label measured
  vs estimated: watts actually recorded are measured; per-load splits,
  runtimes, and costs derived from them are estimates and must be
  labelled as such.

## Wording guardrail

This ADR is written generically on purpose: it describes load
categories, not a device inventory, and it contains no personal
identifiers — no serials, emails, addresses, IPs, or account details.
The specific deployment inventory lives outside this repo.

## Consequences

- Docs, the one-pager, and any future reporting must carry the
  load-attribution note in generic wording.
- No per-load breakdown may be inferred from station totals without an
  explicit measurement or a labelled estimate.
