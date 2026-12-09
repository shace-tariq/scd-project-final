"""All Postgres tables (Guide Figure 1). Application data (M2) and the knowledge base (M6, M7) share one database.

Changes go through Alembic migrations in ideadb/migrations; never edit the schema by hand.
"""

from __future__ import annotations

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)

EMBED_DIM = 384
metadata = MetaData()

# ---------------------------------------------------------------- application data (M2)

users = Table(
    "users",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("email", String(255), nullable=False, unique=True),
    Column("hash", String(255), nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

profiles = Table(
    "profiles",
    metadata,
    Column("user_id", String(32), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("skills", JSON, nullable=False, default=list),
    Column("hours_per_week", Float, nullable=False, default=10),
    Column("weeks_available", Float, nullable=False, default=12),
    Column("team_size", Integer, nullable=False, default=1),
    Column("compute", String(16), nullable=False, default="laptop"),
    Column("goal", String(32), nullable=False, default="portfolio"),
    Column("interests", JSON, nullable=False, default=list),
    Column("version", Integer, nullable=False, default=1),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), onupdate=func.now()),
)

ideas = Table(
    "ideas",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("user_id", String(32), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("title", String(255), nullable=False),
    Column("source", String(16), nullable=False, default="own"),  # own | generated
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

idea_versions = Table(
    "idea_versions",
    metadata,
    Column("idea_id", String(32), ForeignKey("ideas.id", ondelete="CASCADE"), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("text", Text, nullable=False),
    Column("change", Text, nullable=True),
    Column("request", JSON, nullable=True),  # the verdict request, so what-if can build version + 1
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

verdicts = Table(
    "verdicts",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("idea_id", String(32), nullable=False),
    Column("version", Integer, nullable=False),
    Column("run_id", String(32), nullable=False, index=True),
    Column("verdict", String(32), nullable=False),
    Column("stability", String(16), nullable=False),
    Column("score", Float, nullable=True),
    Column("confidence", Float, nullable=False),
    Column("body", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Index("ix_verdicts_idea_version", "idea_id", "version"),
)

dimension_scores = Table(
    "dimension_scores",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("verdict_id", Integer, ForeignKey("verdicts.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("dimension", String(32), nullable=False),
    Column("score", Float, nullable=True),
    Column("conf", Float, nullable=False),
    Column("evidence", JSON, nullable=False, default=list),
)

runs = Table(
    "runs",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("user_id", String(32), nullable=False, index=True),
    Column("kind", String(16), nullable=False),  # validate | discover | challenge
    Column("idea_id", String(32), nullable=True),
    Column("status", String(32), nullable=False),
    Column("result", JSON, nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

approvals = Table(
    "approvals",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(32), nullable=False, index=True),
    Column("action", String(64), nullable=False),
    Column("decision", String(16), nullable=False),  # approved | declined
    Column("cost_usd", Float, nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)

traces_index = Table(
    "traces_index",
    metadata,
    Column("run_id", String(32), primary_key=True),
    Column("cost", Float, nullable=False, default=0),
    Column("latency", Integer, nullable=False, default=0),
    Column("status", String(32), nullable=False),
    Column("steps", Integer, nullable=False, default=0),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), onupdate=func.now()),
)

conversations = Table(
    "conversations",
    metadata,
    Column("idea_id", String(32), primary_key=True),
    Column("turns", JSON, nullable=False, default=list),
)

# ---------------------------------------------------------------- knowledge base (M6, M6i, M7)

cards = Table(
    "cards",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("name", String(255), nullable=False),
    Column("one_liner", Text, nullable=False),
    Column("problem", Text, nullable=False, default=""),
    Column("customer", Text, nullable=False, default=""),
    Column("niche", String(32), nullable=True, index=True),
    Column("niche_tags", JSON, nullable=False, default=list),
    Column("kind", String(16), nullable=False, default="product"),
    Column("score", Integer, nullable=False, default=0),
    Column("published_at", Date, nullable=True, index=True),
    Column("text", Text, nullable=False),
    Column("dedupe_key", String(64), nullable=False, unique=True),
)

card_sources = Table(
    "card_sources",
    metadata,
    Column("card_id", String(32), ForeignKey("cards.id", ondelete="CASCADE"), primary_key=True),
    Column("platform", String(32), primary_key=True),
    Column("url", Text, nullable=False),
    Column("fetched_at", Date, nullable=False),
)

chunks = Table(
    "chunks",
    metadata,
    Column("chunk_id", String(48), primary_key=True),  # card_id#cN, used as evidence id
    Column("card_id", String(32), ForeignKey("cards.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("text", Text, nullable=False),
    Column("embedding", Vector(EMBED_DIM), nullable=False),
    Column("date", Date, nullable=True),
)

niches = Table(
    "niches",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("name", String(255), nullable=False),
    Column("size", Integer, nullable=False),
    Column("trend_slope", Float, nullable=False),
    Column("status", String(16), nullable=False),  # rising | flat | saturated | declining
    Column("keywords", JSON, nullable=False, default=list),
    Column("gaps", JSON, nullable=False, default=list),
)

niche_stats = Table(
    "niche_stats",
    metadata,
    Column("niche_id", String(32), ForeignKey("niches.id", ondelete="CASCADE"), primary_key=True),
    Column("month", String(7), primary_key=True),  # YYYY-MM
    Column("launches", Integer, nullable=False, default=0),
    Column("mentions", Integer, nullable=False, default=0),
)

ingestion_runs = Table(
    "ingestion_runs",
    metadata,
    Column("run_id", String(32), primary_key=True),
    Column("source", String(64), nullable=False),
    Column("added", Integer, nullable=False),
    Column("updated", Integer, nullable=False, default=0),
    Column("dropped", Integer, nullable=False),
    Column("finished_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("ok", Boolean, nullable=False, default=True),
    UniqueConstraint("run_id", name="uq_ingestion_run"),
)
