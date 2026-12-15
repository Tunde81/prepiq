"""Verification codes expire: users.verification_expires_at.

First versioned migration. The schema predates Alembic (restored from production), so every statement here is
idempotent (IF NOT EXISTS) and safe to run against the existing database.

Revision ID: 0001_verification_expiry
Revises:
"""
from alembic import op

revision = "0001_verification_expiry"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS verification_expires_at TIMESTAMP WITH TIME ZONE")
    # Codes issued before this migration had no expiry at all. Give them the normal 15-minute window from now
    # instead of voiding them, so anyone mid-sign-up can still finish; after that they must request a new code.
    op.execute(
        "UPDATE users SET verification_expires_at = now() + interval '15 minutes' "
        "WHERE is_verified = FALSE AND verification_token IS NOT NULL AND verification_expires_at IS NULL"
    )


def downgrade():
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS verification_expires_at")
