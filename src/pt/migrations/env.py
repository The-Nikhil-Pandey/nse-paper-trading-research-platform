from alembic import context

from pt.db.engine import get_engine
from pt.db.models import Base

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    from pt.db.engine import app_url
    context.configure(url=app_url().render_as_string(hide_password=True), target_metadata=target_metadata,
                      literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    with get_engine().connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
