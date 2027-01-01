---
title: Lantern Release Checklist
source: sample
source_type: text
date: '2026-02-02'
tags:
- alpha
- release
- sample
source_kind: raw
---

# Lantern release checklist (team wiki, February 2026)

Fictional sample source.

Every six weeks, on the Thursday after the Tuesday review:

1. Freeze the main branch at 10:00. Only fixes for release blockers go in after that.
2. Run the full test suite and the search benchmark (see the search design notes). A drop of
   more than 10% in search speed blocks the release.
3. Write the release notes: new features first, then fixes, then known problems.
4. Tag the release `vYEAR.N` (the first release of 2026 was `v2026.1`).
5. Announce it in the team channel and in the monthly newsletter.

If a blocker is found after the freeze, the release moves by one week, never more; a second
blocker moves the work to the next release instead.
