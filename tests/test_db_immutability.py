"""Live-DB check that raw bars cannot be updated or deleted. Runs inside a rolled-back transaction."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from pt.db.engine import get_engine

pytestmark = pytest.mark.db


@pytest.mark.parametrize("stmt", [
    "UPDATE price_bars_raw SET close = close + 1 WHERE id = :id",
    "DELETE FROM price_bars_raw WHERE id = :id",
])
def test_raw_bars_are_append_only(stmt):
    with get_engine().connect() as c:
        trans = c.begin()
        try:
            rid = c.execute(text("SELECT MIN(id) FROM price_bars_raw")).scalar()
            if rid is None:
                pytest.skip("no bars stored yet")
            with pytest.raises(OperationalError, match="append-only"):
                c.execute(text(stmt), {"id": rid})
        finally:
            trans.rollback()
