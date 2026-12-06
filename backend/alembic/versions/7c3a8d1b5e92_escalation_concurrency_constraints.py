"""escalation_concurrency_constraints

Revision ID: 7c3a8d1b5e92
Revises: 4094b6f90a2a
Create Date: 2026-12-06 04:46:00.000000
"""

from alembic import context, op
import sqlalchemy as sa


revision = "7c3a8d1b5e92"
down_revision = "4094b6f90a2a"
branch_labels = None
depends_on = None


def _add_check_constraint(table_name: str, constraint_name: str, condition: str, dialect_name: str) -> None:
    if dialect_name == "sqlite":
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.create_check_constraint(constraint_name, condition)
    else:
        op.create_check_constraint(constraint_name, table_name, condition)


def _drop_check_constraint(table_name: str, constraint_name: str, dialect_name: str) -> None:
    if dialect_name == "sqlite":
        with op.batch_alter_table(table_name) as batch_op:
            batch_op.drop_constraint(constraint_name, type_="check")
    else:
        op.drop_constraint(constraint_name, table_name, type_="check")


def upgrade() -> None:
    if context.is_offline_mode():
        op.add_column("human_reviews", sa.Column("escalation_id", sa.String(length=36), nullable=True))
        op.create_foreign_key(
            "fk_human_reviews_escalation_id",
            "human_reviews",
            "escalation_records",
            ["escalation_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index(op.f("ix_human_reviews_escalation_id"), "human_reviews", ["escalation_id"], unique=False)
        op.create_index(
            "uq_human_reviews_escalation_resolved",
            "human_reviews",
            ["escalation_id"],
            unique=True,
            postgresql_where=sa.text("decision = 'RESOLVED' AND escalation_id IS NOT NULL"),
        )
        op.create_index(
            "ix_escalation_call_status",
            "escalation_records",
            ["call_record_id", "status"],
            unique=False,
        )
        op.create_index(
            "ix_finding_call_review_status",
            "safety_findings",
            ["call_record_id", "review_status"],
            unique=False,
        )
        op.create_check_constraint(
            "ck_escalation_status_valid",
            "escalation_records",
            "status IN ('OPEN', 'IN_REVIEW', 'RESOLVED')",
        )
        op.create_check_constraint(
            "ck_finding_review_status_valid",
            "safety_findings",
            "review_status IN ('PENDING', 'CONFIRMED', 'FALSE_POSITIVE')",
        )
        return

    bind = op.get_bind()
    dialect_name = bind.dialect.name
    inspector = sa.inspect(bind)

    hr_cols = {c["name"] for c in inspector.get_columns("human_reviews")}
    if "escalation_id" not in hr_cols:
        if dialect_name == "sqlite":
            with op.batch_alter_table("human_reviews") as batch_op:
                batch_op.add_column(sa.Column("escalation_id", sa.String(length=36), nullable=True))
                batch_op.create_foreign_key(
                    "fk_human_reviews_escalation_id",
                    "escalation_records",
                    ["escalation_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
        else:
            op.add_column("human_reviews", sa.Column("escalation_id", sa.String(length=36), nullable=True))
            op.create_foreign_key(
                "fk_human_reviews_escalation_id",
                "human_reviews",
                "escalation_records",
                ["escalation_id"],
                ["id"],
                ondelete="SET NULL",
            )

    hr_indexes = {ix["name"] for ix in inspector.get_indexes("human_reviews")}
    if op.f("ix_human_reviews_escalation_id") not in hr_indexes:
        op.create_index(op.f("ix_human_reviews_escalation_id"), "human_reviews", ["escalation_id"], unique=False)
    if "uq_human_reviews_escalation_resolved" not in hr_indexes:
        op.create_index(
            "uq_human_reviews_escalation_resolved",
            "human_reviews",
            ["escalation_id"],
            unique=True,
            postgresql_where=sa.text("decision = 'RESOLVED' AND escalation_id IS NOT NULL"),
            sqlite_where=sa.text("decision = 'RESOLVED' AND escalation_id IS NOT NULL"),
        )

    esc_indexes = {ix["name"] for ix in inspector.get_indexes("escalation_records")}
    if "ix_escalation_call_status" not in esc_indexes:
        op.create_index(
            "ix_escalation_call_status",
            "escalation_records",
            ["call_record_id", "status"],
            unique=False,
        )

    finding_indexes = {ix["name"] for ix in inspector.get_indexes("safety_findings")}
    if "ix_finding_call_review_status" not in finding_indexes:
        op.create_index(
            "ix_finding_call_review_status",
            "safety_findings",
            ["call_record_id", "review_status"],
            unique=False,
        )

    esc_checks = {c.get("name") for c in inspector.get_check_constraints("escalation_records")}
    if "ck_escalation_status_valid" not in esc_checks:
        _add_check_constraint(
            "escalation_records",
            "ck_escalation_status_valid",
            "status IN ('OPEN', 'IN_REVIEW', 'RESOLVED')",
            dialect_name,
        )

    finding_checks = {c.get("name") for c in inspector.get_check_constraints("safety_findings")}
    if "ck_finding_review_status_valid" not in finding_checks:
        _add_check_constraint(
            "safety_findings",
            "ck_finding_review_status_valid",
            "review_status IN ('PENDING', 'CONFIRMED', 'FALSE_POSITIVE')",
            dialect_name,
        )


def downgrade() -> None:
    if context.is_offline_mode():
        op.drop_constraint("ck_finding_review_status_valid", "safety_findings", type_="check")
        op.drop_constraint("ck_escalation_status_valid", "escalation_records", type_="check")
        op.drop_index("ix_finding_call_review_status", table_name="safety_findings")
        op.drop_index("ix_escalation_call_status", table_name="escalation_records")
        op.drop_index("uq_human_reviews_escalation_resolved", table_name="human_reviews")
        op.drop_index(op.f("ix_human_reviews_escalation_id"), table_name="human_reviews")
        op.drop_constraint("fk_human_reviews_escalation_id", "human_reviews", type_="foreignkey")
        op.drop_column("human_reviews", "escalation_id")
        return

    bind = op.get_bind()
    dialect_name = bind.dialect.name
    inspector = sa.inspect(bind)

    finding_checks = {c.get("name") for c in inspector.get_check_constraints("safety_findings")}
    if "ck_finding_review_status_valid" in finding_checks:
        _drop_check_constraint("safety_findings", "ck_finding_review_status_valid", dialect_name)

    esc_checks = {c.get("name") for c in inspector.get_check_constraints("escalation_records")}
    if "ck_escalation_status_valid" in esc_checks:
        _drop_check_constraint("escalation_records", "ck_escalation_status_valid", dialect_name)

    finding_indexes = {ix["name"] for ix in inspector.get_indexes("safety_findings")}
    if "ix_finding_call_review_status" in finding_indexes:
        op.drop_index("ix_finding_call_review_status", table_name="safety_findings")

    esc_indexes = {ix["name"] for ix in inspector.get_indexes("escalation_records")}
    if "ix_escalation_call_status" in esc_indexes:
        op.drop_index("ix_escalation_call_status", table_name="escalation_records")

    hr_indexes = {ix["name"] for ix in inspector.get_indexes("human_reviews")}
    if "uq_human_reviews_escalation_resolved" in hr_indexes:
        op.drop_index("uq_human_reviews_escalation_resolved", table_name="human_reviews")
    if op.f("ix_human_reviews_escalation_id") in hr_indexes:
        op.drop_index(op.f("ix_human_reviews_escalation_id"), table_name="human_reviews")

    hr_cols = {c["name"] for c in inspector.get_columns("human_reviews")}
    if "escalation_id" in hr_cols:
        if dialect_name == "sqlite":
            with op.batch_alter_table("human_reviews") as batch_op:
                batch_op.drop_column("escalation_id")
        else:
            op.drop_constraint("fk_human_reviews_escalation_id", "human_reviews", type_="foreignkey")
            op.drop_column("human_reviews", "escalation_id")
