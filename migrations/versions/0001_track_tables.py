"""create track_event and track_reject_stats

Revision ID: 0001_track_tables
Revises:
Create Date: 2026-12-12
"""
from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_track_tables"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = os.getenv("TRACK_DB_SCHEMA", "public")


def upgrade() -> None:
    op.execute('CREATE SCHEMA IF NOT EXISTS "' + SCHEMA + '"')
    op.create_table(
        "track_event",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("event_name", sa.String(length=64), nullable=False),
        sa.Column("anon_id", sa.String(length=64), nullable=True),
        sa.Column("contact_id", sa.String(length=64), nullable=True),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column("props", postgresql.JSONB(), nullable=False),
        sa.Column("props_redacted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("deprecated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("client_ts", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        schema=SCHEMA,
    )
    op.create_index("ix_track_event_name_received", "track_event", ["event_name", "received_at"], schema=SCHEMA)
    op.create_index("ix_track_event_anon", "track_event", ["anon_id"], schema=SCHEMA)

    op.create_table(
        "track_reject_stats",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("stat_date", sa.Date(), nullable=False),
        sa.Column("event_name", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.String(length=48), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("stat_date", "event_name", "reason", name="uq_track_reject_stats_date_event_reason"),
        schema=SCHEMA,
    )
    op.create_index("ix_track_reject_stats_date", "track_reject_stats", ["stat_date"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_index("ix_track_reject_stats_date", table_name="track_reject_stats", schema=SCHEMA)
    op.drop_table("track_reject_stats", schema=SCHEMA)
    op.drop_index("ix_track_event_anon", table_name="track_event", schema=SCHEMA)
    op.drop_index("ix_track_event_name_received", table_name="track_event", schema=SCHEMA)
    op.drop_table("track_event", schema=SCHEMA)
