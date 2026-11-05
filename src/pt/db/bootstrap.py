"""One-time creation of the project database and its limited application user.

Only touches: the `paper_trading` database and the `pt_app` user. Never reads or alters other databases.
All statements are idempotent (IF NOT EXISTS) and non-destructive.
"""
from __future__ import annotations

import logging

from sqlalchemy import create_engine, text

from pt.config import get_secrets
from pt.db.engine import admin_url

log = logging.getLogger(__name__)

APP_PRIVILEGES = ("SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, REFERENCES, "
                  "CREATE VIEW, SHOW VIEW, TRIGGER, LOCK TABLES")


def bootstrap(app_host: str = "%") -> None:
    s = get_secrets()
    if s.db_user == s.db_admin_user:
        raise RuntimeError("DB_USER must be a dedicated user, not the admin user")
    eng = create_engine(admin_url(), connect_args={"connect_timeout": 15})
    with eng.connect() as c:
        version = c.execute(text("SELECT VERSION()")).scalar()
        log.info("connected as admin; server version %s", version)
        c.execute(text(f"CREATE DATABASE IF NOT EXISTS `{s.db_name}` "
                       "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))
        exists = c.execute(text("SELECT COUNT(*) FROM mysql.user WHERE user=:u AND host=:h"),
                           {"u": s.db_user, "h": app_host}).scalar()
        if exists:
            c.execute(text("ALTER USER :u@:h IDENTIFIED BY :p"),
                      {"u": s.db_user, "h": app_host, "p": s.db_pass.get_secret_value()})
            log.info("app user exists; password synced from .env")
        else:
            c.execute(text("CREATE USER :u@:h IDENTIFIED BY :p"),
                      {"u": s.db_user, "h": app_host, "p": s.db_pass.get_secret_value()})
            log.info("created app user")
        c.execute(text(f"GRANT {APP_PRIVILEGES} ON `{s.db_name}`.* TO :u@:h"),
                  {"u": s.db_user, "h": app_host})
        c.execute(text("FLUSH PRIVILEGES"))
        c.commit()
    eng.dispose()
    log.info("bootstrap complete: database=%s user=%s@%s (privileges limited to this database)",
             s.db_name, s.db_user, app_host)
