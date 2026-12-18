"""phone push alerts: encrypted ntfy topic per user, push delivery mark per notification

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_preferences", sa.Column("push_url", sa.String(2048), nullable=True))
    op.add_column("user_preferences", sa.Column("push_token", sa.String(1024), nullable=True))
    op.add_column("notifications", sa.Column("pushed_at", sa.DateTime(timezone=True),
                                             nullable=True))


def downgrade() -> None:
    op.drop_column("notifications", "pushed_at")
    op.drop_column("user_preferences", "push_token")
    op.drop_column("user_preferences", "push_url")
