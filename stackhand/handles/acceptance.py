"""H15. End-to-end acceptance ledger (all 36 handles), H12 promotion records, and toolkit inventory.

Provides strictly typed, serializable acceptance records used for:
- H-P7 (H15) end-to-end verification across all 36 catalog handles (14 Type A, 10 Type B, 12 inspection),
- Promoting the three H12 additions (``host.log_errors``, ``host.ssh_access``, ``web.cert_expiry``)
  to production status after verifying full, empty, partial/boundary, error, and live outcomes,
- Handing off anonymized live observation samples and the toolkit-owned file inventory to Group E
  (``E-F06`` / ``E-F07``) without leaking private keys or public host IPs.
"""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal, cast

from .catalog import HANDLES_BY_NAME, HandleKind, TagFamily
from .installer_script import (
    INFLUXDATA_APT_LIST_PATH,
    INFLUXDATA_KEYRING_PATH,
    PROTECTED_PATHS,
    TOOLKIT_COLLECTORS_DIR,
    TOOLKIT_CONFIG_DIR,
    TOOLKIT_CURSOR_DIR,
    TOOLKIT_INSTANCE_STATE_PATH,
    TOOLKIT_LOG_DIR,
    TOOLKIT_MANIFEST_PATH,
    TOOLKIT_STATE_DIR,
    TOOLKIT_TELEGRAF_DROPIN_PATH,
    TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
)
from .observations import parse_observation_line
from .profiles import ALL_17_SOURCES, ToolkitManifest
from .results import HandleError, Observation

H15_LEDGER_SCHEMA_VERSION = "h15-acceptance-ledger-v1"

H12HandleName = Literal["host.log_errors", "host.ssh_access", "web.cert_expiry"]
InputOrigin = Literal[
    "live_telegraf",
    "live_host_read",
    "synthetic_history_same_reader",
    "marked_substitution",
]
OutcomeKind = Literal["observation", "handle_error"]

H12_PROMOTED_HANDLES: tuple[H12HandleName, ...] = (
    "host.log_errors",
    "host.ssh_access",
    "web.cert_expiry",
)

H_P7_OWN_CHECK_IDS: tuple[str, ...] = (
    "H-P7-T01",
    "H-P7-T02",
    "H-P7-T03",
    "H-P7-T04",
    "H-P7-T05",
    "H-P7-T12",
)
H_P7_JOINT_CHECK_IDS: tuple[str, ...] = (
    "H-P7-T06",
    "H-P7-T07",
    "H-P7-T08",
    "H-P7-T09",
    "H-P7-T10",
    "H-P7-T11",
)
H_P7_ALL_CHECK_IDS: tuple[str, ...] = tuple(f"H-P7-T{idx:02d}" for idx in range(1, 13))

EXPECTED_LIVE_NON_GPU_SOURCES: tuple[str, ...] = tuple(
    spec.src for spec in ALL_17_SOURCES if spec.src != "gpu"
)

_VALID_KINDS: frozenset[str] = frozenset({"A", "B", "inspection"})
_VALID_TAGS: frozenset[str] = frozenset({"host", "web", "docker", "universal"})
_VALID_INPUT_ORIGINS: frozenset[str] = frozenset(
    {
        "live_telegraf",
        "live_host_read",
        "synthetic_history_same_reader",
        "marked_substitution",
    }
)
_VALID_OUTCOME_KINDS: frozenset[str] = frozenset({"observation", "handle_error"})
_VALID_H12_NAMES: frozenset[str] = frozenset(H12_PROMOTED_HANDLES)

_COLLECTOR_FILENAMES: tuple[str, ...] = (
    "stackhand-dirs.py",
    "stackhand-jobs.py",
    "stackhand-backup-files.py",
    "stackhand-journal-execd.py",
    "stackhand-web-errors-execd.py",
    "stackhand-docker-events-execd.py",
)

_PRIVATE_KEY_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_SHADOW_HASH_RE = re.compile(r"\$(?:1|2[aby]?|5|6|y)\$[A-Za-z0-9./$+=]{12,}")
_IPV4_RE = re.compile(r"(?<![0-9.])(\d{1,3}(?:\.\d{1,3}){3})(?![0-9.])")
_ALLOWED_DOC_NETWORKS: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
)


def _require_non_empty_str(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} должно быть непустой строкой.")
    return value


def _require_strict_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{label} должно быть строгим булевым значением bool, получено {type(value).__name__}.")
    return value


def _is_allowed_anonymized_ipv4(ip_text: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(ip_text)
    except ValueError:
        return True
    if addr.is_loopback or addr.is_private or addr.is_unspecified or addr.is_link_local:
        return True
    return any(addr in net for net in _ALLOWED_DOC_NETWORKS)


def assert_no_ledger_secrets(payload: Any, *, context: str = "ledger") -> None:
    """Reject private keys, shadow hashes, and non-anonymized public IPv4 addresses."""
    if isinstance(payload, str):
        if _PRIVATE_KEY_RE.search(payload):
            raise ValueError(f"Обнаружен приватный SSH-ключ в {context}.")
        if _SHADOW_HASH_RE.search(payload):
            raise ValueError(f"Обнаружен хеш пароля (/etc/shadow) в {context}.")
        for match in _IPV4_RE.finditer(payload):
            candidate = match.group(1)
            if not _is_allowed_anonymized_ipv4(candidate):
                raise ValueError(
                    f"Обнаружен необезличенный публичный IPv4-адрес {candidate!r} в {context}."
                )
        return
    if isinstance(payload, Mapping):
        for key, value in payload.items():
            assert_no_ledger_secrets(str(key), context=f"{context}.key")
            assert_no_ledger_secrets(value, context=f"{context}.{key}")
        return
    if isinstance(payload, (list, tuple)):
        for idx, item in enumerate(payload):
            assert_no_ledger_secrets(item, context=f"{context}[{idx}]")


def toolkit_owned_file_inventory(manifest: ToolkitManifest | None = None) -> tuple[str, ...]:
    """Return canonical sorted paths owned by the Stackhand toolkit for Group E cleanup auditing.

    Guaranteed to exclude all ``PROTECTED_PATHS`` (E07/H05 stand stubs and sudoers).
    """
    paths: set[str] = {
        INFLUXDATA_KEYRING_PATH,
        INFLUXDATA_APT_LIST_PATH,
        TOOLKIT_CONFIG_DIR,
        TOOLKIT_MANIFEST_PATH,
        TOOLKIT_STATE_DIR,
        TOOLKIT_INSTANCE_STATE_PATH,
        TOOLKIT_CURSOR_DIR,
        TOOLKIT_COLLECTORS_DIR,
        TOOLKIT_LOG_DIR,
        TOOLKIT_TELEGRAF_MAIN_CONF_PATH,
        TOOLKIT_TELEGRAF_DROPIN_PATH,
    }
    for script_name in _COLLECTOR_FILENAMES:
        paths.add(f"{TOOLKIT_COLLECTORS_DIR}/{script_name}")

    sources = (
        manifest.active_sources
        if manifest is not None
        else tuple(spec.src for spec in ALL_17_SOURCES)
    )
    log_dir = manifest.log_dir if manifest is not None else TOOLKIT_LOG_DIR
    for src in sources:
        paths.add(f"{log_dir}/{src}.jsonl")

    paths.difference_update(PROTECTED_PATHS)
    return tuple(sorted(paths))


@dataclass(frozen=True)
class HandleVerificationEntry:
    """Acceptance verification entry for a single handle in the 36-handle catalog."""

    handle_name: str
    kind: HandleKind
    tag: TagFamily
    actual_source: str
    input_origin: InputOrigin
    outcome_kind: OutcomeKind
    verified: bool
    summary_note: str
    sample_wire: str | None = None

    def __post_init__(self) -> None:
        _require_non_empty_str(self.handle_name, "handle_name")
        if self.handle_name not in HANDLES_BY_NAME:
            raise ValueError(f"Ручка {self.handle_name!r} отсутствует в каталоге CATALOG.")
        handle = HANDLES_BY_NAME[self.handle_name]

        if self.kind not in _VALID_KINDS:
            raise ValueError(f"Некорректный вид ручки kind={self.kind!r}.")
        if self.kind != handle.kind:
            raise ValueError(
                f"Вид ручки {self.handle_name!r} ({self.kind!r}) не совпадает с каталогом ({handle.kind!r})."
            )
        if self.tag not in _VALID_TAGS:
            raise ValueError(f"Некорректный тег tag={self.tag!r}.")
        if self.tag != handle.tag_family:
            raise ValueError(
                f"Тег ручки {self.handle_name!r} ({self.tag!r}) не совпадает с каталогом "
                f"({handle.tag_family!r})."
            )

        _require_non_empty_str(self.actual_source, "actual_source")
        if self.input_origin not in _VALID_INPUT_ORIGINS:
            raise ValueError(f"Некорректное происхождение входа input_origin={self.input_origin!r}.")
        if self.outcome_kind not in _VALID_OUTCOME_KINDS:
            raise ValueError(f"Некорректный вид исхода outcome_kind={self.outcome_kind!r}.")
        _require_strict_bool(self.verified, "verified")
        _require_non_empty_str(self.summary_note, "summary_note")

        if self.sample_wire is not None:
            _require_non_empty_str(self.sample_wire, "sample_wire")
            assert_no_ledger_secrets(self.sample_wire, context=f"entry.{self.handle_name}.sample_wire")
            parsed = json.loads(self.sample_wire)
            if self.outcome_kind == "observation":
                Observation.model_validate(parsed)
            else:
                HandleError.model_validate(parsed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "handle_name": self.handle_name,
            "kind": self.kind,
            "tag": self.tag,
            "actual_source": self.actual_source,
            "input_origin": self.input_origin,
            "outcome_kind": self.outcome_kind,
            "verified": self.verified,
            "summary_note": self.summary_note,
            "sample_wire": self.sample_wire,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> HandleVerificationEntry:
        if not isinstance(raw, Mapping):
            raise TypeError("HandleVerificationEntry требует mapping.")
        sample_raw = raw.get("sample_wire")
        if sample_raw is not None and not isinstance(sample_raw, str):
            raise TypeError("sample_wire должен быть строкой или None.")
        return cls(
            handle_name=_require_non_empty_str(raw.get("handle_name"), "handle_name"),
            kind=cast(HandleKind, _require_non_empty_str(raw.get("kind"), "kind")),
            tag=cast(TagFamily, _require_non_empty_str(raw.get("tag"), "tag")),
            actual_source=_require_non_empty_str(raw.get("actual_source"), "actual_source"),
            input_origin=cast(InputOrigin, _require_non_empty_str(raw.get("input_origin"), "input_origin")),
            outcome_kind=cast(OutcomeKind, _require_non_empty_str(raw.get("outcome_kind"), "outcome_kind")),
            verified=_require_strict_bool(raw.get("verified"), "verified"),
            summary_note=_require_non_empty_str(raw.get("summary_note"), "summary_note"),
            sample_wire=sample_raw,
        )


@dataclass(frozen=True)
class H12PromotionRecord:
    """Promotion gate record for one of the three H12 additions."""

    handle_name: H12HandleName
    full_case_passed: bool
    empty_case_passed: bool
    partial_or_boundary_case_passed: bool
    error_case_passed: bool
    live_verified: bool
    promoted: bool

    def __post_init__(self) -> None:
        if self.handle_name not in _VALID_H12_NAMES:
            raise ValueError(
                f"H12PromotionRecord допускает только {H12_PROMOTED_HANDLES}, получено {self.handle_name!r}."
            )
        flags = (
            _require_strict_bool(self.full_case_passed, "full_case_passed"),
            _require_strict_bool(self.empty_case_passed, "empty_case_passed"),
            _require_strict_bool(self.partial_or_boundary_case_passed, "partial_or_boundary_case_passed"),
            _require_strict_bool(self.error_case_passed, "error_case_passed"),
            _require_strict_bool(self.live_verified, "live_verified"),
        )
        promoted = _require_strict_bool(self.promoted, "promoted")
        if promoted and not all(flags):
            raise ValueError(
                f"Перевод ручки H12 {self.handle_name!r} в продуктовый статус невозможен без прохождения "
                "всех проверок (full, empty, partial/boundary, error, live)."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "handle_name": self.handle_name,
            "full_case_passed": self.full_case_passed,
            "empty_case_passed": self.empty_case_passed,
            "partial_or_boundary_case_passed": self.partial_or_boundary_case_passed,
            "error_case_passed": self.error_case_passed,
            "live_verified": self.live_verified,
            "promoted": self.promoted,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> H12PromotionRecord:
        if not isinstance(raw, Mapping):
            raise TypeError("H12PromotionRecord требует mapping.")
        return cls(
            handle_name=cast(H12HandleName, _require_non_empty_str(raw.get("handle_name"), "handle_name")),
            full_case_passed=_require_strict_bool(raw.get("full_case_passed"), "full_case_passed"),
            empty_case_passed=_require_strict_bool(raw.get("empty_case_passed"), "empty_case_passed"),
            partial_or_boundary_case_passed=_require_strict_bool(
                raw.get("partial_or_boundary_case_passed"), "partial_or_boundary_case_passed"
            ),
            error_case_passed=_require_strict_bool(raw.get("error_case_passed"), "error_case_passed"),
            live_verified=_require_strict_bool(raw.get("live_verified"), "live_verified"),
            promoted=_require_strict_bool(raw.get("promoted"), "promoted"),
        )


@dataclass(frozen=True)
class H15AcceptanceLedger:
    """Complete H-P7 (H15) end-to-end acceptance ledger covering all 36 handles and A/I/U/E checks."""

    schema_version: str
    toolkit_version: str
    telegraf_version: str
    entries: tuple[HandleVerificationEntry, ...]
    h12_promotions: tuple[H12PromotionRecord, ...]
    own_checks: dict[str, bool]
    joint_checks: dict[str, bool]
    clean_probe_restore_zero_diff: bool
    live_samples_by_src: dict[str, str]
    toolkit_file_inventory: tuple[str, ...]

    def __post_init__(self) -> None:
        _require_non_empty_str(self.schema_version, "schema_version")
        _require_non_empty_str(self.toolkit_version, "toolkit_version")
        _require_non_empty_str(self.telegraf_version, "telegraf_version")
        if not isinstance(self.entries, tuple) or not all(
            isinstance(item, HandleVerificationEntry) for item in self.entries
        ):
            raise TypeError("entries должен быть кортежем HandleVerificationEntry.")
        if not isinstance(self.h12_promotions, tuple) or not all(
            isinstance(item, H12PromotionRecord) for item in self.h12_promotions
        ):
            raise TypeError("h12_promotions должен быть кортежем H12PromotionRecord.")
        if not isinstance(self.own_checks, dict):
            raise TypeError("own_checks должен быть словарём dict[str, bool].")
        for check_id, passed in self.own_checks.items():
            _require_non_empty_str(check_id, "own_checks key")
            _require_strict_bool(passed, f"own_checks[{check_id!r}]")
        if not isinstance(self.joint_checks, dict):
            raise TypeError("joint_checks должен быть словарём dict[str, bool].")
        for check_id, passed in self.joint_checks.items():
            _require_non_empty_str(check_id, "joint_checks key")
            _require_strict_bool(passed, f"joint_checks[{check_id!r}]")
        _require_strict_bool(self.clean_probe_restore_zero_diff, "clean_probe_restore_zero_diff")
        if not isinstance(self.live_samples_by_src, dict):
            raise TypeError("live_samples_by_src должен быть словарём dict[str, str].")
        for src, sample_line in self.live_samples_by_src.items():
            _require_non_empty_str(src, "live_samples_by_src key")
            _require_non_empty_str(sample_line, f"live_samples_by_src[{src!r}]")
        if not isinstance(self.toolkit_file_inventory, tuple) or not all(
            isinstance(path, str) and path.startswith("/") and "\x00" not in path
            for path in self.toolkit_file_inventory
        ):
            raise ValueError(
                "toolkit_file_inventory должен быть кортежем абсолютных путей Linux без U+0000."
            )

    def entry_for(self, handle_name: str) -> HandleVerificationEntry:
        """Return the ledger entry for ``handle_name`` or raise ``KeyError``."""
        for entry in self.entries:
            if entry.handle_name == handle_name:
                return entry
        raise KeyError(f"В ведомости H15 отсутствует запись для ручки {handle_name!r}.")

    def entries_by_origin(self, origin: InputOrigin) -> tuple[HandleVerificationEntry, ...]:
        """Return all verification entries matching ``origin``."""
        return tuple(entry for entry in self.entries if entry.input_origin == origin)

    def validate_complete_36(self) -> None:
        """Strictly validate full 36-handle coverage, H12 promotion, checks, live samples, and hygiene."""
        if self.schema_version != H15_LEDGER_SCHEMA_VERSION:
            raise ValueError(
                f"Ожидается schema_version={H15_LEDGER_SCHEMA_VERSION!r}, получено {self.schema_version!r}."
            )

        assert_no_ledger_secrets(self.to_dict(), context="h15_acceptance_ledger")

        # 1. Exact 36 unique handles matching CATALOG 1-to-1
        names = [e.handle_name for e in self.entries]
        if len(names) != len(set(names)):
            dups = sorted({n for n in names if names.count(n) > 1})
            raise ValueError(f"В ведомости H15 обнаружены дублирующиеся имена ручек: {dups}.")

        expected_names = set(HANDLES_BY_NAME.keys())
        actual_names = set(names)
        missing = sorted(expected_names - actual_names)
        extra = sorted(actual_names - expected_names)
        if missing or extra or len(self.entries) != 36:
            raise ValueError(
                f"Ведомость H15 должна содержать ровно 36 уникальных ручек CATALOG "
                f"(получено {len(self.entries)}, отсутствуют={missing}, лишние={extra})."
            )

        kind_counts = {
            "A": sum(1 for e in self.entries if e.kind == "A"),
            "B": sum(1 for e in self.entries if e.kind == "B"),
            "inspection": sum(1 for e in self.entries if e.kind == "inspection"),
        }
        if kind_counts != {"A": 14, "B": 10, "inspection": 12}:
            raise ValueError(f"Неверное распределение ручек по видам: {kind_counts}.")

        unverified = sorted(e.handle_name for e in self.entries if not e.verified)
        if unverified:
            raise ValueError(f"Неподтверждённые ручки в ведомости H15: {unverified}.")

        # 2. All 3 H12 handles present, unique, and promoted
        h12_names = [rec.handle_name for rec in self.h12_promotions]
        if len(h12_names) != len(set(h12_names)) or set(h12_names) != _VALID_H12_NAMES:
            raise ValueError(
                f"h12_promotions должен содержать ровно 3 уникальные ручки H12: {H12_PROMOTED_HANDLES}."
            )
        not_promoted = sorted(rec.handle_name for rec in self.h12_promotions if not rec.promoted)
        if not_promoted:
            raise ValueError(f"Не все дополнения H12 переведены в продуктовый статус: {not_promoted}.")

        # 3. Clear separation between own checks and joint checks covering all H-P7-T01..T12
        own_keys = set(self.own_checks.keys())
        joint_keys = set(self.joint_checks.keys())
        overlap = sorted(own_keys & joint_keys)
        if overlap:
            raise ValueError(f"Пересечение между own_checks и joint_checks: {overlap}.")
        if not own_keys or not joint_keys:
            raise ValueError("Отчёт H15 обязан разделять собственные (own_checks) и совместные (joint_checks) проверки.")
        combined = own_keys | joint_keys
        missing_checks = sorted(set(H_P7_ALL_CHECK_IDS) - combined)
        if missing_checks:
            raise ValueError(f"В ведомости H15 отсутствуют проверки: {missing_checks}.")
        failed_own = sorted(k for k, ok in self.own_checks.items() if not ok)
        failed_joint = sorted(k for k, ok in self.joint_checks.items() if not ok)
        if failed_own or failed_joint:
            raise ValueError(
                f"Не все проверки H-P7 пройдены (own={failed_own}, joint={failed_joint})."
            )

        # 4. Zero-diff clean-probe baseline restore confirmation
        if not self.clean_probe_restore_zero_diff:
            raise ValueError("clean_probe_restore_zero_diff должен быть True после восстановления E07.")

        # 5. Live Telegraf JSONL samples parse cleanly with canonical observation parser
        missing_live_srcs = sorted(
            set(EXPECTED_LIVE_NON_GPU_SOURCES) - set(self.live_samples_by_src.keys())
        )
        if missing_live_srcs:
            raise ValueError(
                f"Отсутствуют живые обезличенные образцы Telegraf для источников: {missing_live_srcs}."
            )
        for src, raw_line in sorted(self.live_samples_by_src.items()):
            parsed, issue = parse_observation_line(
                raw_line,
                line_number=1,
                supported_versions=(self.toolkit_version,),
            )
            if issue is not None or parsed is None:
                detail = issue.detail if issue is not None else "empty"
                raise ValueError(
                    f"Образец live_samples_by_src[{src!r}] не прошёл разбор parse_observation_line: {detail}"
                )
            if parsed.src != src:
                raise ValueError(
                    f"Образец live_samples_by_src[{src!r}] имеет несовпадающий tags.src={parsed.src!r}."
                )

        # 6. Toolkit file inventory completeness & protected-path safety
        inv_set = set(self.toolkit_file_inventory)
        protected_leak = sorted(inv_set & PROTECTED_PATHS)
        if protected_leak:
            raise ValueError(
                f"toolkit_file_inventory не должен включать защищённые пути стенда: {protected_leak}."
            )
        mandatory_toolkit_paths = {
            TOOLKIT_MANIFEST_PATH,
            TOOLKIT_INSTANCE_STATE_PATH,
            TOOLKIT_TELEGRAF_DROPIN_PATH,
            TOOLKIT_LOG_DIR,
            TOOLKIT_COLLECTORS_DIR,
        }
        missing_inv = sorted(mandatory_toolkit_paths - inv_set)
        if missing_inv:
            raise ValueError(
                f"В toolkit_file_inventory отсутствуют обязательные пути тулкита: {missing_inv}."
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "toolkit_version": self.toolkit_version,
            "telegraf_version": self.telegraf_version,
            "entries": [entry.to_dict() for entry in self.entries],
            "h12_promotions": [rec.to_dict() for rec in self.h12_promotions],
            "own_checks": dict(sorted(self.own_checks.items())),
            "joint_checks": dict(sorted(self.joint_checks.items())),
            "clean_probe_restore_zero_diff": self.clean_probe_restore_zero_diff,
            "live_samples_by_src": dict(sorted(self.live_samples_by_src.items())),
            "toolkit_file_inventory": list(self.toolkit_file_inventory),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> H15AcceptanceLedger:
        if not isinstance(raw, Mapping):
            raise TypeError("H15AcceptanceLedger требует mapping.")
        raw_entries = raw.get("entries")
        if not isinstance(raw_entries, (list, tuple)):
            raise TypeError("entries должен быть списком объектов HandleVerificationEntry.")
        raw_h12 = raw.get("h12_promotions")
        if not isinstance(raw_h12, (list, tuple)):
            raise TypeError("h12_promotions должен быть списком объектов H12PromotionRecord.")
        raw_own = raw.get("own_checks")
        if not isinstance(raw_own, Mapping):
            raise TypeError("own_checks должен быть объектом.")
        raw_joint = raw.get("joint_checks")
        if not isinstance(raw_joint, Mapping):
            raise TypeError("joint_checks должен быть объектом.")
        raw_samples = raw.get("live_samples_by_src")
        if not isinstance(raw_samples, Mapping):
            raise TypeError("live_samples_by_src должен быть объектом.")
        raw_inv = raw.get("toolkit_file_inventory")
        if not isinstance(raw_inv, (list, tuple)):
            raise TypeError("toolkit_file_inventory должен быть списком строк.")

        return cls(
            schema_version=_require_non_empty_str(raw.get("schema_version"), "schema_version"),
            toolkit_version=_require_non_empty_str(raw.get("toolkit_version"), "toolkit_version"),
            telegraf_version=_require_non_empty_str(raw.get("telegraf_version"), "telegraf_version"),
            entries=tuple(HandleVerificationEntry.from_dict(item) for item in raw_entries),
            h12_promotions=tuple(H12PromotionRecord.from_dict(item) for item in raw_h12),
            own_checks={
                _require_non_empty_str(k, "own_checks key"): _require_strict_bool(v, f"own_checks[{k!r}]")
                for k, v in raw_own.items()
            },
            joint_checks={
                _require_non_empty_str(k, "joint_checks key"): _require_strict_bool(
                    v, f"joint_checks[{k!r}]"
                )
                for k, v in raw_joint.items()
            },
            clean_probe_restore_zero_diff=_require_strict_bool(
                raw.get("clean_probe_restore_zero_diff"), "clean_probe_restore_zero_diff"
            ),
            live_samples_by_src={
                _require_non_empty_str(k, "live_samples_by_src key"): _require_non_empty_str(
                    v, f"live_samples_by_src[{k!r}]"
                )
                for k, v in raw_samples.items()
            },
            toolkit_file_inventory=tuple(str(p) for p in raw_inv),
        )


__all__ = [
    "EXPECTED_LIVE_NON_GPU_SOURCES",
    "H12_PROMOTED_HANDLES",
    "H15_LEDGER_SCHEMA_VERSION",
    "H_P7_ALL_CHECK_IDS",
    "H_P7_JOINT_CHECK_IDS",
    "H_P7_OWN_CHECK_IDS",
    "H12HandleName",
    "H12PromotionRecord",
    "H15AcceptanceLedger",
    "HandleVerificationEntry",
    "InputOrigin",
    "OutcomeKind",
    "assert_no_ledger_secrets",
    "toolkit_owned_file_inventory",
]
