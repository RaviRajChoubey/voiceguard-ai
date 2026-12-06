"""rbac_users_sessions

Revision ID: 8f4b2c1d9e03
Revises: 7c3a8d1b5e92
Create Date: 2026-12-06 05:18:00.000000
"""

from alembic import context, op
import sqlalchemy as sa


revision = "8f4b2c1d9e03"
down_revision = "7c3a8d1b5e92"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if context.is_offline_mode():
        op.create_table(
            "user_accounts",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("username", sa.String(length=64), nullable=False),
            sa.Column("email", sa.String(length=255), nullable=False),
            sa.Column("full_name", sa.String(length=128), nullable=False),
            sa.Column("role", sa.String(length=32), nullable=False),
            sa.Column("password_hash", sa.String(length=255), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint("role IN ('ADMIN', 'REVIEWER', 'ANALYST', 'AUDITOR')", name="ck_user_role_valid"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(op.f("ix_user_accounts_email"), "user_accounts", ["email"], unique=True)
        op.create_index(op.f("ix_user_accounts_is_active"), "user_accounts", ["is_active"], unique=False)
        op.create_index(op.f("ix_user_accounts_role"), "user_accounts", ["role"], unique=False)
        op.create_index(op.f("ix_user_accounts_username"), "user_accounts", ["username"], unique=True)

        op.create_table(
            "user_sessions",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.String(length=36), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("token_type", sa.String(length=16), nullable=False),
            sa.Column("label", sa.String(length=128), nullable=True),
            sa.Column("is_revoked", sa.Boolean(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["user_id"], ["user_accounts.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(op.f("ix_user_sessions_expires_at"), "user_sessions", ["expires_at"], unique=False)
        op.create_index(op.f("ix_user_sessions_is_revoked"), "user_sessions", ["is_revoked"], unique=False)
        op.create_index(op.f("ix_user_sessions_token_hash"), "user_sessions", ["token_hash"], unique=True)
        op.create_index(op.f("ix_user_sessions_user_id"), "user_sessions", ["user_id"], unique=False)

        op.add_column("escalation_records", sa.Column("assigned_reviewer_id", sa.String(length=128), nullable=True))
        op.create_index(
            op.f("ix_escalation_records_assigned_reviewer_id"),
            "escalation_records",
            ["assigned_reviewer_id"],
            unique=False,
        )
        return

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "user_accounts" not in existing_tables:
        op.create_table(
            "user_accounts",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("username", sa.String(length=64), nullable=False),
            sa.Column("email", sa.String(length=255), nullable=False),
            sa.Column("full_name", sa.String(length=128), nullable=False),
            sa.Column("role", sa.String(length=32), nullable=False),
            sa.Column("password_hash", sa.String(length=255), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint("role IN ('ADMIN', 'REVIEWER', 'ANALYST', 'AUDITOR')", name="ck_user_role_valid"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(op.f("ix_user_accounts_email"), "user_accounts", ["email"], unique=True)
        op.create_index(op.f("ix_user_accounts_is_active"), "user_accounts", ["is_active"], unique=False)
        op.create_index(op.f("ix_user_accounts_role"), "user_accounts", ["role"], unique=False)
        op.create_index(op.f("ix_user_accounts_username"), "user_accounts", ["username"], unique=True)

    if "user_sessions" not in existing_tables:
        op.create_table(
            "user_sessions",
            sa.Column("id", sa.String(length=36), nullable=False),
            sa.Column("user_id", sa.String(length=36), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("token_type", sa.String(length=16), nullable=False),
            sa.Column("label", sa.String(length=128), nullable=True),
            sa.Column("is_revoked", sa.Boolean(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(["user_id"], ["user_accounts.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(op.f("ix_user_sessions_expires_at"), "user_sessions", ["expires_at"], unique=False)
        op.create_index(op.f("ix_user_sessions_is_revoked"), "user_sessions", ["is_revoked"], unique=False)
        op.create_index(op.f("ix_user_sessions_token_hash"), "user_sessions", ["token_hash"], unique=True)
        op.create_index(op.f("ix_user_sessions_user_id"), "user_sessions", ["user_id"], unique=False)

    esc_cols = {c["name"] for c in inspector.get_columns("escalation_records")}
    if "assigned_reviewer_id" not in esc_cols:
        op.add_column("escalation_records", sa.Column("assigned_reviewer_id", sa.String(length=128), nullable=True))

    esc_indexes = {ix["name"] for ix in inspector.get_indexes("escalation_records")}
    if op.f("ix_escalation_records_assigned_reviewer_id") not in esc_indexes:
        op.create_index(
            op.f("ix_escalation_records_assigned_reviewer_id"),
            "escalation_records",
            ["assigned_reviewer_id"],
            unique=False,
        )


def downgrade() -> None:
    if context.is_offline_mode():
        op.drop_index(op.f("ix_escalation_records_assigned_reviewer_id"), table_name="escalation_records")
        op.drop_column("escalation_records", "assigned_reviewer_id")
        op.drop_index(op.f("ix_user_sessions_user_id"), table_name="user_sessions")
        op.drop_index(op.f("ix_user_sessions_token_hash"), table_name="user_sessions")
        op.drop_index(op.f("ix_user_sessions_is_revoked"), table_name="user_sessions")
        op.drop_index(op.f("ix_user_sessions_expires_at"), table_name="user_sessions")
        op.drop_table("user_sessions")
        op.drop_index(op.f("ix_user_accounts_username"), table_name="user_accounts")
        op.drop_index(op.f("ix_user_accounts_role"), table_name="user_accounts")
        op.drop_index(op.f("ix_user_accounts_is_active"), table_name="user_accounts")
        op.drop_index(op.f("ix_user_accounts_email"), table_name="user_accounts")
        op.drop_table("user_accounts")
        return

    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    esc_indexes = {ix["name"] for ix in inspector.get_indexes("escalation_records")}
    if op.f("ix_escalation_records_assigned_reviewer_id") in esc_indexes:
        op.drop_index(op.f("ix_escalation_records_assigned_reviewer_id"), table_name="escalation_records")
    esc_cols = {c["name"] for c in inspector.get_columns("escalation_records")}
    if "assigned_reviewer_id" in esc_cols:
        op.drop_column("escalation_records", "assigned_reviewer_id")

    if "user_sessions" in existing_tables:
        op.drop_index(op.f("ix_user_sessions_user_id"), table_name="user_sessions")
        op.drop_index(op.f("ix_user_sessions_token_hash"), table_name="user_sessions")
        op.drop_index(op.f("ix_user_sessions_is_revoked"), table_name="user_sessions")
        op.drop_index(op.f("ix_user_sessions_expires_at"), table_name="user_sessions")
        op.drop_table("user_sessions")

    if "user_accounts" in existing_tables:
        op.drop_index(op.f("ix_user_accounts_username"), table_name="user_accounts")
        op.drop_index(op.f("ix_user_accounts_role"), table_name="user_accounts")
        op.drop_index(op.f("ix_user_accounts_is_active"), table_name="user_accounts")
        op.drop_index(op.f("ix_user_accounts_email"), table_name="user_accounts")
        op.drop_table("user_accounts")
