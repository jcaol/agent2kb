---
title: "Full-text search"
date: "2026-03-09"
last_refreshed: "2026-03-09"
tags: [concept]
type: concept
source_kind: concept
auto_generated: true
references: 2
source_pages:
  - 2026-01-15-Alpha-Project-Facts-5a1c7e20
  - 2026-03-09-Search-Design-Notes-c27e9a04
---

# Full-text search

In Lantern, full-text search is the first of two steps: an index of every word in the notes
narrows a query to a few hundred candidates, which a scorer then ranks
([[Search Design Notes]]). Making notes easy to find is why the project exists at all
([[Alpha Project Facts]]).

The index is updated incrementally, so a large collection of notes stays fast to search after
each change.
