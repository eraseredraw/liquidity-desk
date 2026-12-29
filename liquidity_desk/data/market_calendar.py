"""Optional verified market holiday / early-close calendar.

No exchange or broker calendar is built into the repository, so by default
``load_calendar()`` returns ``{}`` and gap detection keeps the empirical
weekday/session rules in ``providers.py``. An operator may supply a verified
calendar JSON via ``LD_MARKET_CALENDAR`` using this schema::

    {
      "_meta": {"source": "broker calendar export", "verified": true,
                "exported_at": "2026-12-26T00:00:00Z"},
      "asset_classes": {
        "forex": {
          "timezone": "America/New_York",
          "full_closures": ["2026-12-25"],
          "early_closes": {"2026-12-24": "13:00"},
          "late_opens": {"2026-12-27": "17:00"}
        }
      }
    }

Dates are local calendar dates in the entry's IANA timezone and times are
local ``HH:MM``. Malformed or unverified documents are rejected loudly; they
never silently relax expected-slot checks. The calendar is only used to mark
*session closures* (expected missing bars); it does not create signals, alter
OHLC data or change strategy/risk rules.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ENV_CALENDAR = "LD_MARKET_CALENDAR"
ALLOWED_ASSET_CLASSES = ("forex", "metal", "index", "crypto")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

_LOCK = threading.Lock()
_CACHE: tuple[str, float, dict] | None = None

DISCLAIMER = (
    "Операторский календарь праздников и ранних закрытий (локальный файл, без сети). "
    "Используется только для исключения ожидаемых закрытых слотов из gap-детектора; "
    "не является сигналом и не меняет торговые правила."
)


def _parse_date(value) -> str | None:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return None
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return None
    return value


def _parse_time(value) -> tuple[int, int] | None:
    if not isinstance(value, str):
        return None
    match = _TIME_RE.match(value)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def validate_calendar_file(data: dict) -> tuple[bool, list[str]]:
    """Validate an operator-supplied calendar document, fail loudly on errors."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return False, ["root must be an object"]
    meta = data.get("_meta")
    if not isinstance(meta, dict):
        errors.append("_meta must be an object")
    else:
        source = meta.get("source")
        if not isinstance(source, str) or not source.strip():
            errors.append("_meta.source is required (real data provenance)")
        if meta.get("verified") is not True:
            errors.append("_meta.verified must be true")
        if "exported_at" in meta and not isinstance(meta["exported_at"], str):
            errors.append("_meta.exported_at must be a string when present")
    asset_classes = data.get("asset_classes")
    if not isinstance(asset_classes, dict) or not asset_classes:
        errors.append("asset_classes must be a non-empty object")
        return False, errors
    for asset_class, entry in asset_classes.items():
        if asset_class not in ALLOWED_ASSET_CLASSES:
            errors.append(f"{asset_class}: unknown asset class")
            continue
        if not isinstance(entry, dict):
            errors.append(f"{asset_class}: entry must be an object")
            continue
        tz_name = entry.get("timezone")
        if not isinstance(tz_name, str) or not tz_name.strip():
            errors.append(f"{asset_class}: timezone is required")
        else:
            try:
                ZoneInfo(tz_name)
            except Exception:
                errors.append(f"{asset_class}: invalid timezone {tz_name!r}")
        closures = entry.get("full_closures", [])
        if not isinstance(closures, list):
            errors.append(f"{asset_class}: full_closures must be an array")
        else:
            seen = set()
            for value in closures:
                parsed = _parse_date(value)
                if parsed is None:
                    errors.append(f"{asset_class}: invalid full_closures date {value!r}")
                elif parsed in seen:
                    errors.append(f"{asset_class}: duplicate full_closures date {parsed}")
                else:
                    seen.add(parsed)
        for field in ("early_closes", "late_opens"):
            mapping = entry.get(field, {})
            if not isinstance(mapping, dict):
                errors.append(f"{asset_class}: {field} must be an object")
                continue
            for date_value, time_value in mapping.items():
                if _parse_date(date_value) is None:
                    errors.append(f"{asset_class}: invalid {field} date {date_value!r}")
                if _parse_time(time_value) is None:
                    errors.append(f"{asset_class}: invalid {field} time {time_value!r}")
        # Conflicting closure specifications are ambiguous; reject instead of guessing.
        if isinstance(closures, list):
            closure_set = set(closures)
            for field in ("early_closes", "late_opens"):
                mapping = entry.get(field)
                if isinstance(mapping, dict):
                    overlap = sorted(closure_set & set(mapping))
                    if overlap:
                        errors.append(
                            f"{asset_class}: date in full_closures and {field}: "
                            + ", ".join(overlap))
    return not errors, errors


def _normalize(data: dict) -> dict:
    out_classes = {}
    for asset_class, entry in (data.get("asset_classes") or {}).items():
        out_classes[asset_class] = {
            "timezone": entry["timezone"],
            "full_closures": tuple(sorted(entry.get("full_closures") or [])),
            "early_closes": {
                date_value: _parse_time(time_value)
                for date_value, time_value in (entry.get("early_closes") or {}).items()
            },
            "late_opens": {
                date_value: _parse_time(time_value)
                for date_value, time_value in (entry.get("late_opens") or {}).items()
            },
        }
    meta = data.get("_meta") or {}
    return {
        "_meta": {
            "source": meta.get("source"),
            "verified": True,
            "exported_at": meta.get("exported_at"),
        },
        "asset_classes": out_classes,
    }


def load_calendar(path: Path | str | None = None, *, force: bool = False) -> dict:
    """Load the validated calendar; no configured file means an empty registry."""
    global _CACHE
    raw = str(path) if path is not None else os.environ.get(ENV_CALENDAR, "").strip()
    if not raw:
        return {}
    target = Path(raw).expanduser()
    with _LOCK:
        try:
            stat = target.stat()
        except OSError as exc:
            raise ValueError(f"{ENV_CALENDAR}: файл недоступен: {exc}") from exc
        if (not force and _CACHE is not None and _CACHE[0] == str(target)
                and _CACHE[1] == stat.st_mtime):
            return _CACHE[2]
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"{ENV_CALENDAR}: невалидный JSON: {exc}") from exc
        ok, errors = validate_calendar_file(data)
        if not ok:
            raise ValueError(f"{ENV_CALENDAR}: календарь отклонён: " + "; ".join(errors))
        normalized = _normalize(data)
        _CACHE = (str(target), stat.st_mtime, normalized)
        return normalized


def reset_cache() -> None:
    """Clear the file cache (used by tests and long-lived diagnostics)."""
    global _CACHE
    with _LOCK:
        _CACHE = None


def closure_state(epoch: float, asset_class: str, calendar: dict | None = None) -> dict:
    """Whether a UTC slot falls into a configured full/early/late closure.

    Unknown asset classes or an unconfigured calendar never claim a closure.
    """
    result = {
        "calendar_configured": bool(calendar),
        "closed": False,
        "reason": None,
        "asset_class": asset_class,
        "local_time": None,
    }
    entry = ((calendar or {}).get("asset_classes") or {}).get(asset_class)
    if not entry:
        return result
    local = datetime.fromtimestamp(float(epoch), tz=timezone.utc).astimezone(
        ZoneInfo(entry["timezone"]))
    result["local_time"] = local.isoformat()
    date_value = local.date().isoformat()
    hm = (local.hour, local.minute)
    if date_value in entry.get("full_closures", ()):
        result.update(closed=True, reason="full_closure")
        return result
    early = (entry.get("early_closes") or {}).get(date_value)
    if early is not None and hm >= early:
        result.update(closed=True, reason="early_close")
        return result
    late = (entry.get("late_opens") or {}).get(date_value)
    if late is not None and hm < late:
        result.update(closed=True, reason="late_open")
        return result
    return result


def describe_calendar(calendar: dict | None) -> dict:
    """JSON-safe summary of a loaded calendar for read-only diagnostics."""
    if not calendar:
        return {"configured": False, "source": None, "asset_classes": {}}
    classes = {}
    for asset_class, entry in sorted((calendar.get("asset_classes") or {}).items()):
        classes[asset_class] = {
            "timezone": entry["timezone"],
            "full_closures": list(entry.get("full_closures") or ()),
            "early_closes": {
                date_value: f"{hm[0]:02d}:{hm[1]:02d}"
                for date_value, hm in sorted((entry.get("early_closes") or {}).items())
            },
            "late_opens": {
                date_value: f"{hm[0]:02d}:{hm[1]:02d}"
                for date_value, hm in sorted((entry.get("late_opens") or {}).items())
            },
        }
    meta = calendar.get("_meta") or {}
    return {
        "configured": True,
        "source": meta.get("source"),
        "verified": bool(meta.get("verified")),
        "exported_at": meta.get("exported_at"),
        "asset_classes": classes,
    }
