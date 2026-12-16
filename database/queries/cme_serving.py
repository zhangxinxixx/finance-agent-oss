"""Read/write prepared documents without calculating or rendering business data."""

from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import select

from database.models.cme_results import CmeResultVersion
from database.models.cme_serving import CmeServingDocument

DOCUMENT_TEMPLATE_VERSION = "cme-serving.v2"
MARKDOWN_TEMPLATE_VERSION = "cme-markdown.zh.v4"
MARKDOWN_TEMPLATES = (DOCUMENT_TEMPLATE_VERSION, "cme-markdown.zh.v3", MARKDOWN_TEMPLATE_VERSION)


def document_template(kind):
    return MARKDOWN_TEMPLATE_VERSION if kind == "markdown" else DOCUMENT_TEMPLATE_VERSION


CONTENT_TYPES = {
    "snapshot": "application/json",
    "decision": "application/json",
    "markdown": "text/markdown; charset=utf-8",
    "visual_json": "application/json",
    "html": "text/html; charset=utf-8",
}


class CmeServingConflict(ValueError):
    pass


def get_serving_document(session, *, result_id, kind, template_version=None):
    """Pure SELECT. Missing projections stay missing; callers must fail closed."""
    template_version = document_template(kind) if template_version is None else template_version
    with session.no_autoflush:
        return session.scalar(select(CmeServingDocument).where(
            CmeServingDocument.result_id == result_id,
            CmeServingDocument.kind == kind,
            CmeServingDocument.template_version == template_version,
        ).execution_options(populate_existing=True))


def put_serving_document(session, *, result_id, kind, body_text, content_type=None,
                         template_version=None):
    """Insert once without commit. Replays preserve the original generation time."""
    template_version = document_template(kind) if template_version is None else template_version
    if kind not in CONTENT_TYPES or not isinstance(body_text, str):
        raise ValueError("known document kind and text body required")
    if not isinstance(template_version, str) or not 0 < len(template_version) <= 64:
        raise ValueError("bounded nonempty template_version required")
    content_type = content_type or CONTENT_TYPES[kind]
    if content_type != CONTENT_TYPES[kind]:
        raise ValueError("content_type does not match document kind")
    with session.no_autoflush:
        result = session.get(CmeResultVersion, result_id)
    if result is None or ((kind == "decision") != (result.result_kind == "cme_options_decision")):
        raise CmeServingConflict("document kind does not match typed result")
    values = dict(result_id=result_id, kind=kind, template_version=template_version,
                  content_type=content_type, body_text=body_text,
                  content_sha256=sha256(body_text.encode("utf-8")).hexdigest())
    # ON CONFLICT waits for a concurrent writer and compares its committed body.
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise ValueError("unsupported serving document backend")
    with session.no_autoflush:
        session.execute(insert(CmeServingDocument).values(
            id=str(uuid4()), generated_at=datetime.now(UTC), **values,
        ).on_conflict_do_nothing(index_elements=["result_id", "kind", "template_version"]))
        document = get_serving_document(session, result_id=result_id, kind=kind, template_version=template_version)
    if any(getattr(document, key) != value for key, value in values.items()):
        raise CmeServingConflict("immutable serving document conflict; use a new template version")
    return document
