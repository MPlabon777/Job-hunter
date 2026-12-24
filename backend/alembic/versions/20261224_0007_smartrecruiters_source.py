"""register the SmartRecruiters job board source

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO job_sources (id, kind, display_name, config, enabled, rate_limit_per_min, "
        "terms_note) VALUES ('019b0000-0000-7000-8000-000000000007', 'smartrecruiters', "
        "'SmartRecruiters job boards', '{}', true, 30, "
        "'Official public Posting API for career pages; read-only, no key needed.') "
        "ON CONFLICT (kind) DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM job_sources WHERE kind = 'smartrecruiters'")
