# Group O — Plan Notes & Promises

- **O-01 → O-02 → O-03:** Close after CP-O1 (35 checks: `O-01-T01..T09`, `O-02-T01..T13`, `O-03-T01..T13`) including live Phoenix tree parity and live TTFT (`O-02-T09`) verification on GPU stand.
- **O-04 || O-05:** Close after CP-O2 (23 checks: `O-04-T01..T11`, `O-05-T01..T12`) including joint SQLite vs exported bundle reconciliation after stand wipe (`O-05-T12`, `O-06-T04`).
- **O-06:** Start full live 489-run `27B` `3/2/1` run on newly provisioned 7-VPS stand + patched TTFT Ollama ASAP after CP-O2 so it completes well inside the 18-hour window; run blocking `40/40` system suite and `clean-probe` install/rollback audit on the exact same revision.
- **O-07:** Build Jinja2 + Pydantic + `markdown-it-py` failure analysis & design-doc generator while `O-06` runs on GPU, then generate full `runs/<id>/failures/{index.md,<case_id>.md}`, incident postmortem, and reproducible `docs/design_doc.md` §9.4–9.5 updates as soon as `O-06` finishes.
