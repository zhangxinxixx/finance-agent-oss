"""Common bases for strict Pydantic contracts."""

from pydantic import BaseModel, ConfigDict


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
