# 0002 — Store: InfluxDB 2 on the Mac mini

- **Date:** 2026-12-13
- **Status:** Accepted (supersedes the earlier SQLite design, below)

## Context

Readings need durable, time-series storage with retention and range
queries for charting. An InfluxDB 2 instance (2.10.1) was verified
running on the Mac mini via Homebrew, healthy on localhost:8086,
installed for another application's monitoring page. No InfluxDB
container exists anywhere in the deployment.

## Decision

Store readings in InfluxDB 2 on the Mac mini, in a dedicated bucket with
a 45-day retention policy (configurable via env, default 45). The
poller writes over the network via the v2 API (line protocol, token
auth). Bucket + token creation is an operator setup step; the poller
never creates buckets or mutates retention at runtime, and reports
configured vs bucket-actual retention on the health endpoint so drift
is visible. Downsampling for long ranges happens at read time; no
InfluxDB tasks in v1.

## Alternatives considered / superseded design

- **SQLite (SUPERSEDED):** an earlier design stored readings in SQLite.
  It was dropped and superseded by this decision once InfluxDB 2 was
  verified live on the Mac mini: no new database to run, retention is a
  native bucket policy, and Flux range/aggregation queries fit charting
  better than hand-rolled SQL. The SQLite design is recorded here as
  considered-and-superseded, not as if it was never proposed.

## Consequences

- The poller depends on the Mac mini / InfluxDB being reachable; when it
  is not, writes buffer (bounded) or drop with a logged gap — never a
  crash-loop (see architecture docs).
- Retention changes are a two-part setup step (env + bucket RP).
- No new database service is introduced anywhere.
