"""register the Workable job board source

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO job_sources (id, kind, display_name, config, enabled, rate_limit_per_min, "
        "terms_note) VALUES ('019b0000-0000-7000-8000-000000000009', 'workable', "
        "'Workable job boards', '{}', true, 30, "
        "'Public careers-widget feed; read-only, no key needed.') "
        "ON CONFLICT (kind) DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM job_sources WHERE kind = 'workable'")
