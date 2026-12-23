"""Keep upload invitations separate from download and share records."""

from alembic import op
import sqlalchemy as sa

revision = "0005_upload_links"
down_revision = "0004_share_controls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 uses current metadata for a fresh installation.
    if sa.inspect(op.get_bind()).has_table("upload_links"):
        return
    op.create_table(
        "upload_links",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(26), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("profile_id", sa.String(), nullable=False),
        sa.Column("path", sa.String(), nullable=False),
        sa.Column("url", sa.String(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("anonymous", sa.Boolean(), nullable=False),
        sa.Column("access_code", sa.String()),
        sa.Column("open_count", sa.Integer(), nullable=False),
        sa.Column("max_opens", sa.Integer()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime()),
    )
    op.create_index("ix_upload_links_user_id", "upload_links", ["user_id"])


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM upload_links LIMIT 1")).first():
        raise RuntimeError("Remove upload links or restore the pre-upgrade backup.")
    op.drop_table("upload_links")
