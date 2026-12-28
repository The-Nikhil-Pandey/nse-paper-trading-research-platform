"""Resolve F&O futures contracts from the Angel scrip master.
Picks the nearest monthly expiry beyond the configured buffer (rollover-aware),
cached daily at .cache/fno_instruments.json so feed/jobs don't re-parse 200MB.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime

from pt.config import ROOT, RetryCfg
from pt.fno.config import get_fno_settings

log = logging.getLogger(__name__)
CACHE = ROOT / ".cache" / "fno_instruments.json"


@dataclass
class FuturesContract:
    underlying: str
    contract: str
    token: str
    expiry: str          # ISO date
    lot_size: int
    is_index: bool


def _parse_expiry(raw: str) -> date | None:
    for fmt in ("%d%b%Y", "%d%b%y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except (ValueError, TypeError):
            continue
    return None


def resolve_contracts(today: date | None = None) -> dict[str, FuturesContract]:
    """underlying -> nearest-expiry futures contract (beyond rollover buffer)."""
    cfg = get_fno_settings()
    today = today or date.today()
    from pt.data.angel import AngelOneProvider
    provider = AngelOneProvider(RetryCfg(attempts=1), ROOT / ".cache")
    wanted = {u.scrip: u.code for u in cfg.all_underlyings}
    indices = cfg.index_codes()
    buffer = cfg.strategy.expiry_buffer_days

    candidates: dict[str, list[tuple[date, dict]]] = {u.code: [] for u in cfg.all_underlyings}
    for row in provider._load_scrip_master():
        if row.get("exch_seg") != "NFO" or row.get("instrumenttype") not in ("FUTSTK", "FUTIDX"):
            continue
        code = wanted.get(row.get("name"))
        if code is None:
            continue
        exp = _parse_expiry(row.get("expiry", ""))
        if exp is None or exp < today:
            continue
        candidates[code].append((exp, row))

    out = {}
    for code, rows in candidates.items():
        if not rows:
            continue
        rows.sort(key=lambda r: r[0])
        pick = next((r for r in rows if (r[0] - today).days >= buffer), rows[0])
        exp, row = pick
        out[code] = FuturesContract(underlying=code, contract=row["symbol"], token=str(row["token"]),
                                    expiry=exp.isoformat(), lot_size=int(row.get("lotsize") or 1),
                                    is_index=code in indices)
    return out


def cached_contracts(today: date | None = None, max_age_s: float = 20 * 3600) -> dict[str, FuturesContract]:
    today = today or date.today()
    if CACHE.exists() and time.time() - CACHE.stat().st_mtime < max_age_s:
        data = {k: FuturesContract(**v) for k, v in json.loads(CACHE.read_text()).items()}
        if all(c.expiry > today.isoformat() or True for c in data.values()):
            return data
    data = resolve_contracts(today)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps({k: asdict(v) for k, v in data.items()}))
    return data
