"""Immutable, disposable serving projections; typed results remain authoritative.

Only Alembic installs PostgreSQL hash/immutability triggers. Documents may be
backfilled after a result commits, but never mutated in place.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from database.models.cme_evidence import EvidenceUTCDateTime
from database.models.cme_results import CmeResultVersion


class CmeServingBase(DeclarativeBase):
    pass


class CmeServingDocument(CmeServingBase):
    __tablename__ = "cme_serving_document"
    __table_args__ = (
        UniqueConstraint("result_id", "kind", "template_version", name="uq_cme_serving_document_identity"),
        CheckConstraint("kind IN ('snapshot','decision','markdown','visual_json','html')", name="ck_cme_serving_kind"),
        CheckConstraint("length(template_version)>0 AND length(content_type)>0", name="ck_cme_serving_template"),
        CheckConstraint("length(content_sha256)=64 AND lower(content_sha256)=content_sha256", name="ck_cme_serving_hash"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    result_id: Mapped[str] = mapped_column(ForeignKey(CmeResultVersion.id, ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(16))
    template_version: Mapped[str] = mapped_column(String(64))
    content_type: Mapped[str] = mapped_column(String(128))
    body_text: Mapped[str] = mapped_column(Text)
    content_sha256: Mapped[str] = mapped_column(String(64))
    generated_at: Mapped[datetime] = mapped_column(EvidenceUTCDateTime())
