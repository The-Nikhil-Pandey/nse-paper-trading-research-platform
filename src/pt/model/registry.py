"""Model versioning in MySQL: every version kept, one promoted at a time."""
from __future__ import annotations

import hashlib
import pickle
from datetime import UTC, datetime

from sqlalchemy import select, update

from pt.db.engine import session_scope
from pt.db.models import ModelVersion
from pt.model.train import CalibratedModel


def save_version(m: CalibratedModel, variant: str, metrics: dict, config_snapshot: dict,
                 promote: bool, reason: str = "") -> str:
    blob = pickle.dumps(m, protocol=pickle.HIGHEST_PROTOCOL)
    version = f"v{datetime.now(UTC):%Y%m%d-%H%M%S}-{variant[:12]}"
    with session_scope() as s:
        if promote:
            s.execute(update(ModelVersion).where(ModelVersion.status == "promoted").values(status="retired"))
        s.add(ModelVersion(version=version, algo="lightgbm+" + m.calib_method, variant=variant,
                           train_from=m.train_range[0], train_to=m.train_range[1], n_train=m.n_train,
                           features=m.features, params={k: v for k, v in m.params.items()}, metrics=metrics,
                           config_snapshot=config_snapshot, artifact=blob,
                           artifact_sha256=hashlib.sha256(blob).hexdigest(),
                           status="promoted" if promote else "candidate", status_reason=reason or None,
                           promoted_at=datetime.now(UTC).replace(tzinfo=None) if promote else None))
    return version


def load_promoted() -> tuple[str, CalibratedModel]:
    with session_scope() as s:
        row = s.execute(select(ModelVersion).where(ModelVersion.status == "promoted")
                        .order_by(ModelVersion.id.desc())).scalars().first()
        if row is None:
            raise LookupError("no promoted model version")
        if hashlib.sha256(row.artifact).hexdigest() != row.artifact_sha256:
            raise ValueError(f"artifact checksum mismatch for {row.version}")
        return row.version, pickle.loads(row.artifact)  # noqa: S301 - our own artifact, checksum verified
