"""Model versioning in MySQL: every version kept, one promoted at a time."""
from __future__ import annotations

import hashlib
import math
import pickle
from datetime import UTC, datetime

from sqlalchemy import select, update

from pt.db.engine import session_scope
from pt.db.models import ModelVersion
from pt.model.train import CalibratedModel


def _safe_metrics(value):
    if isinstance(value, dict):
        return {key: _safe_metrics(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_metrics(item) for item in value]
    if hasattr(value, "item"):
        value = value.item()
    return None if isinstance(value, float) and not math.isfinite(value) else value


def save_version(m: CalibratedModel, variant: str, metrics: dict, config_snapshot: dict,
                 promote: bool, reason: str = "", status: str | None = None,
                 expected_current: str | None = None) -> str:
    blob = pickle.dumps(m, protocol=pickle.HIGHEST_PROTOCOL)
    version = f"v{datetime.now(UTC):%Y%m%d-%H%M%S}-{variant[:12]}"
    with session_scope() as s:
        if promote:
            if expected_current is not None:
                active = s.execute(select(ModelVersion.version).where(
                    ModelVersion.status == "promoted").with_for_update()).scalars().all()
                if active != ([expected_current] if expected_current else []):
                    raise ValueError("promoted model changed while evaluating; retry without replacing it")
            s.execute(update(ModelVersion).where(ModelVersion.status == "promoted").values(status="retired"))
        s.add(ModelVersion(version=version, algo="lightgbm+" + m.calib_method, variant=variant,
                           train_from=m.train_range[0], train_to=m.train_range[1], n_train=m.n_train,
                           features=m.features, params={k: v for k, v in m.params.items()},
                           metrics=_safe_metrics(metrics), config_snapshot=config_snapshot, artifact=blob,
                           artifact_sha256=hashlib.sha256(blob).hexdigest(),
                           status="promoted" if promote else (status or "candidate"), status_reason=reason or None,
                           promoted_at=datetime.now(UTC).replace(tzinfo=None) if promote else None))
    return version


def promoted_info() -> dict | None:
    """Metadata of the promoted version (no artifact)."""
    with session_scope() as s:
        row = s.execute(select(ModelVersion.version, ModelVersion.n_train, ModelVersion.metrics,
                               ModelVersion.train_to, ModelVersion.promoted_at).where(ModelVersion.status == "promoted")
                        .order_by(ModelVersion.id.desc())).first()
        return None if row is None else {"version": row.version, "n_train": row.n_train, "metrics": row.metrics or {},
                                         "train_to": row.train_to, "promoted_at": row.promoted_at}


def prune_artifacts(keep_last: int = 30) -> int:
    """Keep metadata of every version forever; drop the binary of old non-promoted versions to save space."""
    with session_scope() as s:
        ids = [r[0] for r in s.execute(select(ModelVersion.id).order_by(ModelVersion.id.desc()))]
        old = ids[keep_last:]
        if not old:
            return 0
        res = s.execute(update(ModelVersion).where(ModelVersion.id.in_(old), ModelVersion.status != "promoted",
                                                   ModelVersion.artifact != b"")
                        .values(artifact=b"", artifact_sha256="pruned"))
        return res.rowcount


def load_promoted() -> tuple[str, CalibratedModel]:
    with session_scope() as s:
        row = s.execute(select(ModelVersion).where(ModelVersion.status == "promoted")
                        .order_by(ModelVersion.id.desc())).scalars().first()
        if row is None:
            raise LookupError("no promoted model version")
        if hashlib.sha256(row.artifact).hexdigest() != row.artifact_sha256:
            raise ValueError(f"artifact checksum mismatch for {row.version}")
        return row.version, pickle.loads(row.artifact)  # noqa: S301 - our own artifact, checksum verified
