"""Migration-owned immutable external evidence store, independent of legacy odds."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from database.models.cme_evidence import EvidenceUTCDateTime


class ExactDecimal(TypeDecorator):
    """Numeric on PG, exact canonical decimal text on SQLite (no float roundtrip)."""

    impl = Numeric(38, 18)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        return dialect.type_descriptor(String(80) if dialect.name == "sqlite" else Numeric(38, 18))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        from apps.features.market_odds.qualification import canonical_decimal, decimal_value

        number = decimal_value(value)
        return canonical_decimal(number) if dialect.name == "sqlite" else number

    def process_result_value(self, value, dialect):
        return Decimal(str(value)) if value is not None else None


class MarketOddsResultBase(DeclarativeBase):
    pass


def _id():
    return str(uuid4())


class MarketOddsResult(MarketOddsResultBase):
    __tablename__ = "market_odds_result"
    __table_args__ = (
        UniqueConstraint("identity_hash"),
        CheckConstraint("domain = 'external_evidence'"),
        CheckConstraint("source_kind = 'jin10_external_market_odds'"),
        CheckConstraint("data_category = 'external_opinion' AND provider_role = 'supplemental_source'"),
        CheckConstraint(
            "length(identity_hash)=64 AND length(input_set_hash)=64 AND length(content_hash)=64 AND length(parse_hash)=64"
        ),
        CheckConstraint("point_count >= 0 AND binding_count >= 0"),
        CheckConstraint("computed_at >= generated_at"),
        CheckConstraint("panel_count IS NULL OR panel_count >= 0"),
        CheckConstraint(
            "source_verification_status IN ('unknown','single_source','multi_source_supported','conflicted')"
        ),
        CheckConstraint("extraction_status IN ('unknown','accepted','needs_review','rejected')"),
    )
    result_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_id)
    domain: Mapped[str] = mapped_column(String(32))
    business_date: Mapped[date] = mapped_column(Date, index=True)
    parse_id: Mapped[str] = mapped_column(String(255))
    parse_hash: Mapped[str] = mapped_column(String(64))
    result_version: Mapped[str] = mapped_column(String(128))
    schema_version: Mapped[str] = mapped_column(String(128))
    parser_version: Mapped[str] = mapped_column(String(128))
    qualification_version: Mapped[str] = mapped_column(String(128))
    article_id: Mapped[str] = mapped_column(String(255))
    feature_id: Mapped[str] = mapped_column(String(255))
    parser_run_id: Mapped[str] = mapped_column(String(255))
    report_id: Mapped[str] = mapped_column(String(255))
    published_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    generated_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    computed_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    feature_schema_version: Mapped[str | None] = mapped_column(String(255))
    source_verification_status: Mapped[str] = mapped_column(String(32))
    extraction_status: Mapped[str] = mapped_column(String(32))
    panel_count: Mapped[int | None] = mapped_column(Integer)
    source_kind: Mapped[str] = mapped_column(String(64))
    data_category: Mapped[str] = mapped_column(String(32))
    provider_role: Mapped[str] = mapped_column(String(32))
    point_count: Mapped[int] = mapped_column(Integer)
    binding_count: Mapped[int] = mapped_column(Integer)
    input_set_hash: Mapped[str] = mapped_column(String(64))
    identity_hash: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    policy_version: Mapped[str] = mapped_column(String(128))
    policy_evidence_binding_id: Mapped[str | None] = mapped_column(String(255))
    max_spread: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    min_liquidity: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    sum_tolerance: Mapped[Decimal | None] = mapped_column(ExactDecimal())


class MarketOddsPoint(MarketOddsResultBase):
    __tablename__ = "market_odds_point"
    __table_args__ = (
        CheckConstraint("CAST(probability AS NUMERIC) >= 0 AND CAST(probability AS NUMERIC) <= 1"),
        CheckConstraint("CAST(extraction_confidence AS NUMERIC) >= 0 AND CAST(extraction_confidence AS NUMERIC) <= 1"),
        CheckConstraint("extraction_status IN ('accepted','needs_review','rejected')"),
        CheckConstraint("direction IS NULL OR direction IN ('up','down','neutral','event')"),
        CheckConstraint("quote_origin IN ('secondary_report','primary_quote','unproven')"),
        CheckConstraint("eligibility IN ('eligible','unknown','rejected')"),
        CheckConstraint("anchor_kind IN ('figure','json')"),
        CheckConstraint("anchor_page_no IS NULL OR anchor_page_no > 0"),
        CheckConstraint("target_numeric IS NULL OR target_text IS NULL"),
        CheckConstraint(
            "(anchor_kind='json' AND anchor_json_locator IS NOT NULL AND anchor_page_no IS NULL AND anchor_figure_id IS NULL AND bbox_x1 IS NULL AND bbox_y1 IS NULL AND bbox_x2 IS NULL AND bbox_y2 IS NULL) OR (anchor_kind='figure' AND anchor_figure_id IS NOT NULL AND anchor_json_locator IS NULL)"
        ),
    )
    result_id: Mapped[str] = mapped_column(
        ForeignKey("market_odds_result.result_id", ondelete="RESTRICT"), primary_key=True
    )
    point_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    item_id: Mapped[str] = mapped_column(String(255))
    panel_id: Mapped[str] = mapped_column(String(255))
    asset: Mapped[str] = mapped_column(String(128))
    event: Mapped[str] = mapped_column(String(255))
    predicate: Mapped[str] = mapped_column(String(255))
    target_numeric: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    target_text: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str | None] = mapped_column(String(128))
    horizon_start: Mapped[date | None] = mapped_column(Date)
    horizon_end: Mapped[date | None] = mapped_column(Date)
    probability: Mapped[Decimal] = mapped_column(ExactDecimal())
    probability_raw: Mapped[str] = mapped_column(Text)
    probability_semantics: Mapped[str] = mapped_column(String(255))
    extraction_status: Mapped[str] = mapped_column(String(32))
    extraction_confidence: Mapped[Decimal] = mapped_column(ExactDecimal())
    original_text: Mapped[str] = mapped_column(Text)
    outcome_label: Mapped[str | None] = mapped_column(Text)
    direction: Mapped[str | None] = mapped_column(String(16))
    validation_flags_known: Mapped[bool] = mapped_column(Boolean)
    anchor_kind: Mapped[str] = mapped_column(String(16))
    anchor_page_no: Mapped[int | None] = mapped_column(Integer)
    anchor_figure_id: Mapped[str | None] = mapped_column(String(255))
    anchor_json_locator: Mapped[str | None] = mapped_column(Text)
    bbox_x1: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    bbox_y1: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    bbox_x2: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    bbox_y2: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    platform_id: Mapped[str | None] = mapped_column(String(128))
    contract_id: Mapped[str | None] = mapped_column(String(255))
    outcome_id: Mapped[str | None] = mapped_column(String(255))
    settlement_rule_version: Mapped[str | None] = mapped_column(String(128))
    settlement_rule_hash: Mapped[str | None] = mapped_column(String(64))
    quote_basis: Mapped[str | None] = mapped_column(String(128))
    quote_observed_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    time_basis: Mapped[str | None] = mapped_column(String(128))
    quote_origin: Mapped[str] = mapped_column(String(32))
    set_id: Mapped[str | None] = mapped_column(String(255))
    mutually_exclusive: Mapped[bool | None] = mapped_column(Boolean)
    exhaustive: Mapped[bool | None] = mapped_column(Boolean)
    expected_outcomes_known: Mapped[bool] = mapped_column(Boolean)
    bid: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    ask: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    volume: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    liquidity: Mapped[Decimal | None] = mapped_column(ExactDecimal())
    readable: Mapped[bool] = mapped_column(Boolean)
    eligibility: Mapped[str] = mapped_column(String(16))
    signature: Mapped[str | None] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))


class MarketOddsSourceBinding(MarketOddsResultBase):
    __tablename__ = "market_odds_source_binding"
    __table_args__ = (
        CheckConstraint("record_kind IN ('raw_file','raw_load','news_fact','unregistered')"),
        CheckConstraint("verification IN ('verified','unproven')"),
        CheckConstraint("role IN ('report','primary_quote','qualification_rule')"),
        CheckConstraint(
            "(record_kind='unregistered' AND raw_file_collected_at IS NULL AND raw_load_completed_at IS NULL AND news_fact_fetched_at IS NULL) OR "
            "(record_kind='raw_file' AND raw_file_collected_at IS NOT NULL AND raw_load_completed_at IS NULL AND news_fact_fetched_at IS NULL) OR "
            "(record_kind='raw_load' AND raw_file_collected_at IS NOT NULL AND raw_load_completed_at IS NOT NULL AND news_fact_fetched_at IS NULL) OR "
            "(record_kind='news_fact' AND raw_file_collected_at IS NULL AND raw_load_completed_at IS NULL AND news_fact_fetched_at IS NOT NULL)"
        ),
        CheckConstraint(
            "(verification='unproven' AND record_kind='unregistered' AND record_id IS NULL AND raw_file_id IS NULL AND role='report') OR (verification='verified' AND record_id IS NOT NULL AND length(sha256)=64)"
        ),
    )
    result_id: Mapped[str] = mapped_column(
        ForeignKey("market_odds_result.result_id", ondelete="RESTRICT"), primary_key=True
    )
    binding_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    record_kind: Mapped[str] = mapped_column(String(16))
    record_id: Mapped[str | None] = mapped_column(String(255))
    raw_file_id: Mapped[str | None] = mapped_column(String(36))
    sha256: Mapped[str | None] = mapped_column(String(64))
    source_key: Mapped[str] = mapped_column(String(128))
    source_url: Mapped[str | None] = mapped_column(Text)
    locator: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(32))
    verification: Mapped[str] = mapped_column(String(16))
    binding_hash: Mapped[str] = mapped_column(String(64))
    raw_file_collected_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    raw_load_completed_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())
    news_fact_fetched_at: Mapped[datetime | None] = mapped_column(EvidenceUTCDateTime())


class PointChild:
    result_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    point_id: Mapped[str] = mapped_column(String(255), primary_key=True)


class MarketOddsOutcomeMember(PointChild, MarketOddsResultBase):
    __tablename__ = "market_odds_outcome_member"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("result_id", "point_id", "outcome_id"),
    )
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    outcome_id: Mapped[str] = mapped_column(String(255))


class MarketOddsValidationFlag(PointChild, MarketOddsResultBase):
    __tablename__ = "market_odds_validation_flag"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("ordinal >= 0 AND ordinal < 128"),
    )
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    flag: Mapped[str] = mapped_column(String(255))


class MarketOddsFieldOrigin(PointChild, MarketOddsResultBase):
    __tablename__ = "market_odds_field_origin"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["result_id", "binding_id"],
            ["market_odds_source_binding.result_id", "market_odds_source_binding.binding_id"],
            ondelete="RESTRICT",
        ),
    )
    field: Mapped[str] = mapped_column(String(128), primary_key=True)
    binding_id: Mapped[str] = mapped_column(String(255))
    locator: Mapped[str] = mapped_column(Text)


class MarketOddsQualificationCheck(PointChild, MarketOddsResultBase):
    __tablename__ = "market_odds_qualification_check"
    __table_args__ = (
        ForeignKeyConstraint(
            ["result_id", "point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("status IN ('pass','unknown','reject')"),
    )
    code: Mapped[str] = mapped_column(String(128), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    version: Mapped[str] = mapped_column(String(128))


class MarketOddsAlias(MarketOddsResultBase):
    __tablename__ = "market_odds_alias"
    __table_args__ = (CheckConstraint("kind IN ('report','feature','parser_run')"),)
    result_id: Mapped[str] = mapped_column(
        ForeignKey("market_odds_result.result_id", ondelete="RESTRICT"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), index=True)


class MarketOddsComparison(MarketOddsResultBase):
    __tablename__ = "market_odds_comparison"
    __table_args__ = (
        ForeignKeyConstraint(
            ["previous_result_id", "previous_point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["result_id", "point_id"],
            ["market_odds_point.result_id", "market_odds_point.point_id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("status='adopted'"),
    )
    result_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    point_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    previous_result_id: Mapped[str] = mapped_column(String(36))
    previous_point_id: Mapped[str] = mapped_column(String(255))
    change_pp: Mapped[Decimal] = mapped_column(ExactDecimal())
    signature: Mapped[str] = mapped_column(String(64))
    qualification_version: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16))


class MarketOddsDocument(MarketOddsResultBase):
    __tablename__ = "market_odds_document"
    result_id: Mapped[str] = mapped_column(
        ForeignKey("market_odds_result.result_id", ondelete="RESTRICT"), primary_key=True
    )
    template_version: Mapped[str] = mapped_column(String(128))
    parent_content_hash: Mapped[str] = mapped_column(String(64))
    document_hash: Mapped[str] = mapped_column(String(64))
    json_document: Mapped[str] = mapped_column(Text)
    markdown_document: Mapped[str] = mapped_column(Text)


class MarketOddsRequest(MarketOddsResultBase):
    """Frozen request origin; publications cannot race to change its time/run."""

    __tablename__ = "market_odds_request"
    __table_args__ = (UniqueConstraint("business_date", "request_id", "run_id", "requested_at"),)
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(255))
    requested_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())


class MarketOddsPublication(MarketOddsResultBase):
    """Attempt and publication ledger. Latest is selected before status gating."""

    __tablename__ = "market_odds_publication"
    __table_args__ = (
        UniqueConstraint("business_date", "request_id", "event_key"),
        ForeignKeyConstraint(
            ["business_date", "request_id", "run_id", "requested_at"],
            [
                "market_odds_request.business_date",
                "market_odds_request.request_id",
                "market_odds_request.run_id",
                "market_odds_request.requested_at",
            ],
            ondelete="RESTRICT",
        ),
        CheckConstraint("status IN ('pending','ready','failed','unavailable')"),
        CheckConstraint("status <> 'ready' OR result_id IS NOT NULL"),
        CheckConstraint("status NOT IN ('failed','unavailable') OR length(trim(coalesce(reason,''))) > 0"),
        Index("ix_market_odds_latest", "business_date", "requested_at", "event_seq"),
    )
    event_seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    business_date: Mapped[date] = mapped_column(Date)
    request_id: Mapped[str] = mapped_column(String(255))
    event_key: Mapped[str] = mapped_column(String(255))
    run_id: Mapped[str] = mapped_column(String(255))
    requested_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
    status: Mapped[str] = mapped_column(String(16))
    result_id: Mapped[str | None] = mapped_column(ForeignKey("market_odds_result.result_id", ondelete="RESTRICT"))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)


MARKET_ODDS_RESULT_TABLES = tuple(MarketOddsResultBase.metadata.sorted_tables)
