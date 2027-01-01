---
date: '2026-03-12'
source: a2kb query
source_kind: query_output
source_meta:
  actor: user
tags:
- output
- query
- has-citations
title: How does Lantern ship a release, and what happens when something breaks?
---

# Query: How does Lantern ship a release, and what happens when something breaks?

Lantern ships every six weeks ([[Release cadence]]). On the Thursday after the Tuesday review
the main branch is frozen at 10:00, the test suite and the search benchmark run, release notes
are written, and the release is tagged `vYEAR.N` and announced ([[Lantern Release Checklist]]).

If something breaks after the freeze, the release moves by one week at most; a second blocker
moves that work to the next release. A search slowdown of more than 10% counts as a blocker
([[Search Design Notes]]).
