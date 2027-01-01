---
compile_date: '2026-02-02'
compile_provider: sample
compiled: true
date: '2026-02-02'
entities:
- Lantern
raw_content_hash: filled-in-when-copied
source: sample
source_kind: article
source_type: text
tags:
- alpha
- checklist
- release
- sample
title: Lantern Release Checklist
---

# Lantern Release Checklist

## Summary

How the alpha team ships a release of Lantern every six weeks: freeze, test, write notes, tag,
announce. A blocker found after the freeze moves the release by one week at most. Part of the
team's [[Release cadence]].

## Steps

1. **Freeze** the main branch at 10:00 on the Thursday after the Tuesday review. Only fixes for
   release blockers go in after that.
2. **Test**: the full test suite and the search benchmark from [[Search Design Notes]]. A drop of
   more than 10% in search speed blocks the release.
3. **Release notes**: new features, then fixes, then known problems.
4. **Tag** as `vYEAR.N`; the first release of 2026 was `v2026.1`.
5. **Announce** in the team channel and the monthly newsletter.

## Blockers

- A blocker after the freeze: the release moves by **one week**, never more.
- A second blocker: that work moves to the next release instead.

## Related

- [[Alpha Project Facts]]
- [[Release cadence]]
