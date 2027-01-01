---
compile_date: '2026-03-09'
compile_provider: sample
compiled: true
date: '2026-03-09'
entities:
- Lantern
raw_content_hash: filled-in-when-copied
source: sample
source_kind: article
source_type: text
tags:
- alpha
- benchmark
- sample
- search
title: Search Design Notes
---

# Search Design Notes

## Summary

Lantern finds notes in two steps: a [[Full-text search]] index narrows the notes to a few hundred
candidates, then a scorer ranks them. A fixed benchmark guards the speed at every release
([[Lantern Release Checklist]]).

## How ranking works

- How many query words appear, and how close together.
- Titles count **three times** as much as body text.
- Notes older than two years rank slightly lower; none are dropped.

## Keeping it fast

- The index is rebuilt incrementally: only notes changed since the last run are read.
- The benchmark is 200 fixed queries over a copy of the notes, under one second in total on a
  laptop. More than 10% slower blocks a release.

## Open questions

- Synonyms ("release" = "version"): postponed to v2026.4.

## Related

- [[Alpha Project Facts]]
- [[Full-text search]]
