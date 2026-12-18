"""strict autopilot rules: US only, posting date required, excluded title words

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_preferences", sa.Column(
        "us_jobs_only", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("user_preferences", sa.Column(
        "require_posting_date", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("user_preferences", sa.Column(
        "excluded_title_words", ARRAY(sa.String()), server_default="{}", nullable=False))


def downgrade() -> None:
    op.drop_column("user_preferences", "excluded_title_words")
    op.drop_column("user_preferences", "require_posting_date")
    op.drop_column("user_preferences", "us_jobs_only")
