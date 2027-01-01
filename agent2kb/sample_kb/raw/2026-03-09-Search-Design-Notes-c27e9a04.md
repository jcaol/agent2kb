---
title: Search Design Notes
source: sample
source_type: text
date: '2026-03-09'
tags:
- alpha
- search
- sample
source_kind: raw
---

# Search design notes

Fictional sample source, written by the alpha team after the v2026.2 release.

Lantern searches notes in two steps. First a full-text index narrows the notes to a few
hundred candidates; then a scorer ranks them by how many query words appear, how close
together they are, and whether they appear in the title.

Decisions:

- The index is rebuilt incrementally: only notes that changed since the last run are read.
- Titles count three times as much as body text.
- Notes older than two years are not dropped, but rank slightly lower.
- The benchmark is 200 fixed queries over a copy of the notes; it must stay under one second
  in total on a laptop.

Open question: whether to add synonyms ("release" = "version"). Postponed to v2026.4.
