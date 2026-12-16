"""Read dated editorial research from the local report registry for the homepage."""
from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, PositiveFloat, model_validator
from sqlalchemy import select

from apps.runtime.output_disposition import is_output_purged
from database.models.engine import SessionLocal
from database.models.report import ReportItem


COMMENTARY_FAMILY = "market_commentary_markdown"
BEIJING = ZoneInfo("Asia/Shanghai")


class PriceZone(BaseModel):
    label: str
    low: PositiveFloat
    high: PositiveFloat

    @model_validator(mode="after")
    def check_bounds(self):
        if self.low > self.high:
            raise ValueError("price zone is reversed")
        return self


class BriefPriceMap(BaseModel):
    source: str
    observed_at: AwareDatetime
    bid: PositiveFloat
    ask: PositiveFloat
    comparison: str
    zones: list[PriceZone]

    @model_validator(mode="after")
    def check_quote(self):
        if self.ask < self.bid:
            raise ValueError("ask is below bid")
        return self


class MarketCommentary(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, str_min_length=1, allow_inf_nan=False)
    as_of: AwareDatetime
    attribution: str
    headline: str
    driver: str
    macro: str
    strategy: str
    price_map: BriefPriceMap | None = None

    @model_validator(mode="after")
    def check_cutoff(self):
        if self.price_map and self.price_map.observed_at > self.as_of:
            raise ValueError("quote is later than the commentary cutoff")
        return self


def read_market_commentary(session, now: datetime) -> dict | None:
    day = now.astimezone(BEIJING).date()
    reports = session.scalars(select(ReportItem).where(
        ReportItem.family == COMMENTARY_FAMILY, ReportItem.asset == "XAUUSD",
        ReportItem.trade_date == day, ReportItem.lifecycle_status == "generated",
    ))
    latest = None
    for report in reports:
        if is_output_purged(report):
            continue
        brief = MarketCommentary.model_validate(report.report_metadata["home_brief"])
        if brief.as_of.astimezone(BEIJING).date() == day and brief.as_of <= now:
            candidate = (brief.as_of, report.report_id)
            if latest is None or candidate > latest[0]:
                latest = (candidate, brief)
    if latest is None:
        return None
    (_, report_id), brief = latest
    return {"report_id": report_id, **brief.model_dump(mode="json")}


def get_market_commentary() -> dict | None:
    with SessionLocal() as session:
        return read_market_commentary(session, datetime.now(BEIJING))
