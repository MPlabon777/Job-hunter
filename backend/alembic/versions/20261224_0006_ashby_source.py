"""register the Ashby job board source

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO job_sources (id, kind, display_name, config, enabled, rate_limit_per_min, "
        "terms_note) VALUES ('019b0000-0000-7000-8000-000000000006', 'ashby', "
        "'Ashby job boards', '{}', true, 30, "
        "'Official public Job Postings API for career pages; read-only, no key needed.') "
        "ON CONFLICT (kind) DO NOTHING"
    )


def downgrade() -> None:
    op.execute("DELETE FROM job_sources WHERE kind = 'ashby'")
