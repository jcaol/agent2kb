# Sample KB

A small, fictional knowledge base (the "alpha" project, codename Lantern) that
`a2kb bootstrap sample` (or `KB_SAMPLE` in the Docker stack) copies into an empty KB, so a
reader, Obsidian or an agent has something to show before anything is ingested or compiled.

- `raw/`: three sources, as `a2kb ingest` would store them.
- `wiki/`: the pages compile would make from them; `raw_content_hash` is filled in when the
  sample is copied, so a later compile sees them as up to date.
- `wiki/concepts/`: two concept pages linking the articles.
- `outputs/`: one saved answer (the compounding loop).

Every fact is invented. Not copied: this README.
