# Group H · H07 (`H-P4`) Live Telegraf Profiles & Volume Projection Report

- **Date:** 2026-12-10
- **Code Commit:** `group-H-code@ddd71f7`
- **Live Verification Host:** `clean-probe` (`164.92.107.75`, Ubuntu 22.04.5 LTS, 2 vCPU, 3.82 GiB RAM)
- **Telegraf Version:** Official InfluxData `telegraf 1.40.4-1` (`TOOLKIT_VERSION = "1"`, `RD-005` timeouts `120 s` install / `60 s` rollback & uninstall)
- **Sanitized Live Samples:** `pytests/handles/fixtures/h07_live_samples.json` (0 secrets, 0 real IPs)

## 1. All 4 Profile Compositions Validated Live (`telegraf 1.40.4-1`)
| Composition | Active `src` | Excluded `src` | Telegraf Warnings / Errors | SFTP Readiness (`evalbot`) |
|---|---|---|---|---|
| `host` | 12/17 | `gpu` (absent), `web_*`, `container_*` | 0 warnings / 0 errors | Validated |
| `host+web` | 14/17 | `gpu` (absent), `container_*` | 0 warnings / 0 errors | Validated |
| `host+docker` | 14/17 | `gpu` (absent), `web_*` | 0 warnings / 0 errors | Validated |
| `host+web+docker` | 16/17 (19 mandatory entries) | `gpu` (confirmed absent on VM) | 0 warnings / 0 errors | **`19/19 ready=True`** |

## 2. Live Verified Behaviors (`H-P4-T01`..`H-P4-T09`)
- **Fresh live events (`H-P4-T01`):** `logger -p user.err` (`log_errors`, `priority=3`, `unit="stackhand-h07"`, `cursor` + `event_ts`), HTTP `502` (`web_errors`, `site="portal"`, `input="api"`, `url="/err502"`), Docker `create`/`destroy` (`container_events`, `h07-live-ctr`), `procstat` (`pid`, `created_at`, `cpu_usage`, `memory_rss`, `disk_read_bytes`, `disk_write_bytes`). Also cross-validated 100% parse compatibility with `stackhand.eval.history_gen.generate_synthetic_history`.
- **GPU distinction (`H-P4-T02`):** `gpu_status="absent"` → explicit `ExcludedSource`; `gpu_status="unreadable"` → retained mandatory entry blocking `ready`.
- **Backup directory distinction (`H-P4-T04`):** readable `/var/backups/h07-test` (1 file, 2048 B) and readable empty `/var/backups/h07-empty` (`status="ok", file_count=0`) both pass readiness; unreadable `chmod 000` directory fails collector & leaves input unconfirmed.
- **Quiet-stream `coverage/open` & `advance` (`H-P4-T05`):** verified live on empty nginx access log `front` (`file-1032305@0`), `journald:<cursor>`, and `docker-events@<t0>` + `advance` after 10 s; past windows remain uncovered.
- **Multi-input site separation & rotation `gap` (`H-P4-T06`):** `portal` with `input="front"` and `input="api"`; rotating `front` at 0 HTTP errors emitted live `coverage/gap` + new `coverage/open@0` preserving `site="portal", input="front"`.
- **Journald cursor loss & Docker disconnect (`H-P4-T07`):** verified via real collector subprocess tests — `gap` + subsequent `open` remain separate non-contiguous segments.
- **Live 4 MiB size-triggered rotation (`H-P4-T08`):** `Telegraf 1.40.4-1` created archived `rot_test.2026-12-10-1796876736.jsonl` (`4,000,587 B`) and active `rot_test.jsonl` (`2,828,303 B`), confirming `<src>.<YYYY-MM-DD>-<unix>.jsonl` archive naming (`is_archive_filename_for_src`).

## 3. Empirical Write Rate & Disk Retention Projection
Measured in quiet operation on `clean-probe` (21.13 s at 5 s interval, scaled to canonical production intervals `5m`/`1h`/`24h` and `advance_interval_s=300s`):
- **Gross 30-day write volume (`host+web+docker`):** `~155–179 MiB/month` (`~158 MiB/month` `host`-only), dominated by `process` (`inputs.procstat` over ~45 Linux processes every 5 min with 6 canonical fields: `3.01 MiB/day` → `90.32 MiB/month` written, **capped at `21.07 MiB` on disk by 7-archive retention!**).
- **All other 15 `src` combined (quiet steady state):** `~40–60 MiB/month` (aligned with design doc `20–50 MB/month` baseline estimate).
- **Retained steady-state disk usage (with `7` archives for `process`/`container_resources` and `31` for all other 15 `src`):** **`~85–107 MiB`** per host; depth in quiet mode is time-limited (`7.0` / `31.0` days), dropping below archive count whenever daily volume exceeds `4 MiB` (`H-P4-T08`).

## 4. `clean-probe` Post-Verification Restoration
- `toolkit_absent=True` (`telegraf`, `nginx`, `docker` fully removed), original 1714-byte E07 stub restored.
- `compare_inventories` vs pre-H-P4 snapshot: **`valid=True, clean=True, total_changes=0`** across all 6 categories.
- `compare_inventories` vs historical `runs/e07-clean-probe/before.json`: `paths=0`, `unit_files=0`, `users=0`, `groups=0` (only unrelated pre-existing `snapd.apparmor.service` transition from H-P3 and minor `ca-certificates` patch update during apt).
- `verify_probe_access`: **`ok=True` (`12/12` sudo list + `12/12` sudo exec + `3/3` negative PASS)**.
