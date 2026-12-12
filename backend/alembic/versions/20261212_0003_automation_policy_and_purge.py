"""automation policy columns; allow account purge of append-only rows

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_preferences", sa.Column(
        "auto_prepare_applications", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("user_preferences", sa.Column(
        "auto_approve_documents", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("user_preferences", sa.Column(
        "max_auto_prepare_per_run", sa.Integer(), server_default="3", nullable=False))
    # Append-only rows stay immutable, except that deleting a whole account (which sets
    # app.purge_user to that user's id for the transaction) may remove that user's
    # application history and audit events.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION refuse_modification() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP = 'DELETE' AND OLD.user_id IS NOT NULL
             AND current_setting('app.purge_user', true) = OLD.user_id::text THEN
            RETURN OLD;
          END IF;
          RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION refuse_modification() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
        END $$;
        """
    )
    op.drop_column("user_preferences", "max_auto_prepare_per_run")
    op.drop_column("user_preferences", "auto_approve_documents")
    op.drop_column("user_preferences", "auto_prepare_applications")
