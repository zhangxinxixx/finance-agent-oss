"""One audited model choice for primary gold reports, read once per job."""
from typing import Literal, get_args

from sqlalchemy.orm import Session

from apps.contracts.common import ContractModel
from database.queries.app_settings import get_app_setting

REPORT_SETTING_KEY = "global.report_model"
ModelName = Literal["gpt-6.3-astra", "gpt-6.2-astra", "gpt-6.2-sol"]
ReasoningEffort = Literal["medium", "high", "xhigh"]
REPORT_MODELS = get_args(ModelName)
REPORT_EFFORTS = get_args(ReasoningEffort)


class ReportModel(ContractModel):
    model: ModelName
    reasoning_effort: ReasoningEffort


DEFAULT_REPORT_MODEL = ReportModel(model="gpt-6.3-astra", reasoning_effort="xhigh")


def read_report_model(db: Session | None = None) -> ReportModel:
    if db is None:
        from database.models.engine import SessionLocal

        with SessionLocal() as session:
            return read_report_model(session)
    record = get_app_setting(db, REPORT_SETTING_KEY)
    return DEFAULT_REPORT_MODEL if record is None else ReportModel.model_validate(record.value_json)
