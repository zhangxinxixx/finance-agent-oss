"""Venue-scoped XAUUSDT linear perpetual market observations (DWD)."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Index, JSON, Numeric, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

from database.models.warehouse import UTCDateTime


class GoldPerpBase(DeclarativeBase):
    type_annotation_map = {Decimal: Numeric(38, 16)}


class Observation:
    # A changed exchange observation is a new version. Raw replay is idempotent.
    fact_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    exchange: Mapped[str] = mapped_column(String(16))
    symbol: Mapped[str] = mapped_column(String(24))
    event_time: Mapped[datetime] = mapped_column(UTCDateTime())
    retrieved_at: Mapped[datetime] = mapped_column(UTCDateTime())
    capture_mode: Mapped[str] = mapped_column(String(12))
    source_url: Mapped[str] = mapped_column(Text)
    raw_path: Mapped[str] = mapped_column(Text)
    run_id: Mapped[str] = mapped_column(String(36))

    @declared_attr.directive
    def __table_args__(cls):
        return (Index(f"ix_{cls.__tablename__}_time", "exchange", "symbol", "event_time", "retrieved_at"),)


class GoldPerpKline(Observation, GoldPerpBase):
    """One completed minute, timestamped at its opening."""

    __tablename__ = "gold_perp_kline"
    open: Mapped[Decimal]
    high: Mapped[Decimal]
    low: Mapped[Decimal]
    close: Mapped[Decimal]
    volume: Mapped[Decimal]
    quote_volume: Mapped[Decimal]
    taker_buy_volume: Mapped[Decimal]
    taker_buy_quote_volume: Mapped[Decimal]
    trade_count: Mapped[int] = mapped_column(BigInteger)


class GoldPerpOI(Observation, GoldPerpBase):
    __tablename__ = "gold_perp_oi"
    interval: Mapped[str] = mapped_column(String(8))
    open_interest: Mapped[Decimal]
    open_interest_quote: Mapped[Decimal | None]


class GoldPerpFunding(Observation, GoldPerpBase):
    __tablename__ = "gold_perp_funding"
    funding_rate: Mapped[Decimal]  # Fraction per actual settlement, not percent.
    mark_price: Mapped[Decimal | None]
    interval_hours: Mapped[int | None]


class GoldPerpTrade(Observation, GoldPerpBase):
    __tablename__ = "gold_perp_trades"
    trade_id: Mapped[str] = mapped_column(String(96))
    side: Mapped[str] = mapped_column(String(4))  # Taker side
    price: Mapped[Decimal]
    quantity: Mapped[Decimal]


class GoldPerpOrderbook(Observation, GoldPerpBase):
    __tablename__ = "gold_perp_orderbook"
    update_id: Mapped[int] = mapped_column(BigInteger)
    sequence: Mapped[int] = mapped_column(BigInteger)
    bids: Mapped[list] = mapped_column(JSON)
    asks: Mapped[list] = mapped_column(JSON)


class GoldPerpLiquidation(Observation, GoldPerpBase):
    __tablename__ = "gold_perp_liquidation"
    event_key: Mapped[str] = mapped_column(String(128))
    side: Mapped[str] = mapped_column(String(4))  # Liquidated position side
    bankruptcy_price: Mapped[Decimal]
    quantity: Mapped[Decimal]
