"""Join deployed provider-session history and the compact CME candidate.

Both parents retain their original identities and DDL. A database at either
parent applies the missing branch before reaching this head; no stamp, table
replacement, or conversion of the retired CME candidates is performed.
"""

revision = "20261026_0022"
down_revision = ("20261025_0021", "20261021_0015")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
