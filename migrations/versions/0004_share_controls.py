"""Persist share settings and counters without rewriting old URLs."""

from alembic import op
import sqlalchemy as sa

revision = "0004_share_controls"
down_revision = "0003_initial_admin_password"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds fresh databases from the current model.
    existing = {
        c["name"] for c in sa.inspect(op.get_bind()).get_columns("file_downloads")
    }
    for column in (
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("anonymous", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("open_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_opens", sa.Integer()),
    ):
        if column.name not in existing:
            op.add_column("file_downloads", column)


def downgrade() -> None:
    # An older server would silently make restricted links public again.
    if (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM file_downloads WHERE source='SHARE' AND "
                "(NOT enabled OR anonymous OR max_opens IS NOT NULL OR expires_at IS NULL OR open_count > 0) LIMIT 1"
            )
        )
        .first()
    ):
        raise RuntimeError(
            "Restore the pre-upgrade backup or remove incompatible shares first."
        )
    for name in ("max_opens", "open_count", "anonymous", "enabled"):
        op.drop_column("file_downloads", name)
