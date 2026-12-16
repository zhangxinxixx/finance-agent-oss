"""Alembic environment for the finance-agent runtime schema."""

from __future__ import annotations

from contextlib import nullcontext
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from database.models.cme_evidence import CmeEvidenceBase
from database.models.cme_results import CmeResultBase
from database.models.cme_publication import CmePublicationBase
from database.models.cme_serving import CmeServingBase
from database.models.cme_observations import CmeObservationBase
from database.models.macro_results import MacroResultBase
from database.models.macro_serving import MacroServingBase
from database.models.fedwatch_results import FedWatchResultBase
from database.models.flow_results import FlowResultBase
from database.models.gold_perp import GoldPerpBase
from database.models.technical_results import TechnicalResultBase
from database.models.calendar_results import CalendarResultBase
from database.models.research_workbench_results import ResearchWorkbenchResultBase
from database.models.market_odds_results import MarketOddsResultBase
from database.models.xauusd_structure import XauusdStructureBase
from database.models.intraday_plan import IntradayPlanBase
from database.models.analysis import AnalysisBase
from database.models.execution import ExecutionBase
from database.models.report import ReportBase
from database.models.task import Base
from database.models.warehouse import WarehouseBase
from database.models.raw_source import RawSourceBase
from database.migrations.runtime import alembic_config_value

# Import model modules that register tables on shared metadata.
from database.models import cme as _cme_models  # noqa: F401
from database.models import playbook as _playbook_models  # noqa: F401

# this is the Alembic Config object
config = getattr(context, "config", None)

# Interpret the config file for Python logging
if config is not None and config.config_file_name is not None:
    # API startup configures request tracing before running migrations.
    # Preserve those loggers when applying Alembic's own logging settings.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# Override sqlalchemy.url from environment variable if available
DATABASE_URL = __import__("os").environ.get("DATABASE_URL")
if config is not None and DATABASE_URL and not config.attributes.get("database_url_explicit", False):
    config.set_main_option("sqlalchemy.url", alembic_config_value(DATABASE_URL))

target_metadata = [
    AnalysisBase.metadata,
    Base.metadata,
    ExecutionBase.metadata,
    ReportBase.metadata,
    WarehouseBase.metadata,
    RawSourceBase.metadata,
    CmeEvidenceBase.metadata,
    CmeResultBase.metadata,
    CmePublicationBase.metadata,
    CmeServingBase.metadata,
    CmeObservationBase.metadata,
    MacroResultBase.metadata,
    MacroServingBase.metadata,
    FedWatchResultBase.metadata,
    FlowResultBase.metadata,
    GoldPerpBase.metadata,
    TechnicalResultBase.metadata,
    CalendarResultBase.metadata,
    ResearchWorkbenchResultBase.metadata,
    MarketOddsResultBase.metadata,
    XauusdStructureBase.metadata,
    IntradayPlanBase.metadata,
]


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (generate SQL without connecting)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        sqlite = connection.dialect.name == "sqlite"
        # sqlite3's legacy transaction mode does not BEGIN for DDL. Own one
        # real transaction for the whole revision chain so a later protective
        # downgrade refusal also rolls back earlier DROP TABLE statements.
        with connection.begin() if sqlite else nullcontext():
            if sqlite:
                connection.exec_driver_sql("BEGIN")
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                **({"transactional_ddl": True} if sqlite else {}),
            )
            with context.begin_transaction():
                context.run_migrations()


if config is not None:
    if context.is_offline_mode():
        run_migrations_offline()
    else:
        run_migrations_online()
