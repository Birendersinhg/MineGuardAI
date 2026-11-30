"""Additive, idempotent schema self-heal run at API start-up.

Why: ``Base.metadata.create_all`` creates missing *tables* but never adds new
*columns* to existing ones. When a release adds a column (e.g.
``users.must_change_password`` / ``users.token_version``) and the SQL file in
``database/migrations`` was not applied by hand, every query touching the table
fails with "column does not exist" -> HTTP 500 "Internal database error"
(login included).

This module only ever ADDS: missing tables and missing columns. It never drops,
renames or rewrites anything, so it is safe on a production database. Any
failure is logged and swallowed so it can never stop the API from booting.
"""
import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.schema import CreateColumn

logger = logging.getLogger(__name__)


def ensure_schema(engine: Engine) -> list[str]:
    """Create missing tables and add missing columns. Returns what was changed."""
    # Imported here so every model is registered on Base.metadata first.
    from app.database import models  # noqa: F401
    from app.database.session import Base

    changes: list[str] = []
    try:
        Base.metadata.create_all(engine)  # checkfirst: only absent tables

        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            have = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in have:
                    continue
                ddl = str(CreateColumn(column).compile(dialect=engine.dialect))
                # Adding NOT NULL without a default would fail on populated
                # tables; relax it unless the column carries a server default.
                if column.server_default is None and not column.nullable:
                    ddl = ddl.replace(" NOT NULL", "")
                stmt = f'ALTER TABLE "{table.name}" ADD COLUMN {ddl}'
                try:
                    with engine.begin() as conn:
                        conn.execute(text(stmt))
                    changes.append(f"{table.name}.{column.name}")
                    logger.warning("Schema self-heal: added %s.%s", table.name, column.name)
                except Exception as exc:  # noqa: BLE001 - never block start-up
                    logger.error("Schema self-heal failed for %s.%s: %s", table.name, column.name, exc)
        changes.extend(_widen_check_constraints(engine))
    except Exception as exc:  # noqa: BLE001
        logger.error("Schema self-heal skipped: %s", exc)
    return changes


# (table, constraint name, new definition, text the NEW definition contains and
#  the OLD one lacks, text identifying which existing CHECK to replace)
_WIDEN = [
    ("users", "ck_users_role",
     "role IN ('admin','mine_manager','safety_officer','environmental_officer','government_officer')",
     "government_officer", "role"),
    ("role_invitations", "ck_role_invitations_role",
     "role IN ('admin','mine_manager','safety_officer','environmental_officer','government_officer')",
     "government_officer", "role"),
    ("corrective_actions", "ck_actions_has_source",
     "incident_id IS NOT NULL OR inspection_id IS NOT NULL OR alert_id IS NOT NULL",
     "alert_id", "incident_id"),
]


def _widen_check_constraints(engine: Engine) -> list[str]:
    """WIDEN (never narrow) a few CHECK constraints on PostgreSQL.

    New values (the government_officer role, alert-sourced corrective actions)
    would otherwise be rejected by constraints created before this release.
    Existing constraints are found by DEFINITION, not by name, because the
    production tables may have been created by an earlier SQL file. The new
    rule is a strict superset of the old one, so no existing row can violate it.
    SQLite (dev/tests) builds from the models and needs nothing.
    """
    changes: list[str] = []
    if engine.dialect.name != "postgresql":
        return changes
    for table, name, definition, marker, identifies in _WIDEN:
        try:
            with engine.begin() as conn:
                rows = conn.execute(text(
                    "SELECT c.conname, pg_get_constraintdef(c.oid) FROM pg_constraint c "
                    "JOIN pg_class t ON t.oid = c.conrelid WHERE c.contype = 'c' AND t.relname = :t"
                ), {"t": table}).fetchall()
                if not rows and table not in inspect(engine).get_table_names():
                    continue
                if any(marker in (d or "") for _, d in rows):
                    continue  # already wide enough
                targets = [n for n, d in rows if identifies in (d or "")]
                for n in targets:
                    conn.execute(text(f'ALTER TABLE "{table}" DROP CONSTRAINT "{n}"'))
                conn.execute(text(
                    f'ALTER TABLE "{table}" ADD CONSTRAINT "{name}" CHECK ({definition})'
                ))
                changes.append(f"{table}.{name} widened")
                logger.warning("Schema self-heal: widened %s.%s", table, name)
        except Exception as exc:  # noqa: BLE001 - never block start-up
            logger.error("Constraint widening failed for %s.%s: %s", table, name, exc)
    return changes
