"""Join immutable market odds and saved research histories.

Both parents retain their original identities and DDL. Upgrading either parent
applies the missing branch before this no-op merge; existing rows stay intact.
"""

revision = "20261105_0033"
down_revision = ("20261103_0031", "20261104_0032")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
