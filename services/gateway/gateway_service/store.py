"""M2 application data: users, versioned profiles, ideas with versions, verdicts, runs, approvals, conversations."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Engine, func, insert, select, update

from ideadb.models import (
    approvals,
    conversations,
    dimension_scores,
    idea_versions,
    ideas,
    profiles,
    runs,
    users,
    verdicts,
)

APP_TABLES = [users, profiles, ideas, idea_versions, verdicts, dimension_scores, runs, approvals, conversations]

PROFILE_FIELDS = ("skills", "hours_per_week", "weeks_available", "team_size", "compute", "goal", "interests")


def new_id() -> str:
    return uuid.uuid4().hex[:16]


class Store:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # ------------------------------------------------------------ users and profiles
    def create_user(self, email: str, pw_hash: str) -> str:
        uid = new_id()
        with self.engine.begin() as c:
            c.execute(insert(users).values(id=uid, email=email.lower(), hash=pw_hash))
            c.execute(insert(profiles).values(user_id=uid, skills=[], interests=[], version=1))
        return uid

    def user_by_email(self, email: str) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            row = c.execute(select(users).where(users.c.email == email.lower())).mappings().first()
        return dict(row) if row else None

    def profile(self, user_id: str) -> dict[str, Any]:
        with self.engine.connect() as c:
            row = c.execute(select(profiles).where(profiles.c.user_id == user_id)).mappings().first()
        if row is None:
            raise KeyError(user_id)
        out = {k: row[k] for k in PROFILE_FIELDS}
        out["version"] = row["version"]
        return out

    def update_profile(self, user_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        """Every change bumps the profile version, so cached verdicts for the old profile are not reused."""
        current = self.profile(user_id)
        values = {k: v for k, v in changes.items() if k in PROFILE_FIELDS}
        if all(current.get(k) == v for k, v in values.items()):
            return current
        with self.engine.begin() as c:
            c.execute(
                update(profiles).where(profiles.c.user_id == user_id).values(**values, version=profiles.c.version + 1)
            )
        return self.profile(user_id)

    # ------------------------------------------------------------ ideas and versions
    def create_idea(self, user_id: str, title: str, text: str, source: str = "own") -> str:
        iid = new_id()
        with self.engine.begin() as c:
            c.execute(insert(ideas).values(id=iid, user_id=user_id, title=title[:255], source=source))
            c.execute(insert(idea_versions).values(idea_id=iid, version=1, text=text, change=None))
        return iid

    def idea(self, user_id: str, idea_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            row = c.execute(select(ideas).where(ideas.c.id == idea_id, ideas.c.user_id == user_id)).mappings().first()
        return dict(row) if row else None

    def list_ideas(self, user_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            rows = c.execute(
                select(ideas).where(ideas.c.user_id == user_id).order_by(ideas.c.created_at.desc())
            ).mappings()
            out = []
            for r in rows:
                last = self.latest_verdict(r["id"], conn=c)
                out.append(
                    {
                        "id": r["id"],
                        "title": r["title"],
                        "source": r["source"],
                        "created_at": str(r["created_at"]),
                        "latest": {k: last[k] for k in ("version", "verdict", "score", "confidence")} if last else None,
                    }
                )
        return out

    def versions(self, idea_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            vs = c.execute(
                select(idea_versions).where(idea_versions.c.idea_id == idea_id).order_by(idea_versions.c.version)
            ).mappings()
            out = []
            for v in vs:
                vd = (
                    c.execute(
                        select(verdicts)
                        .where(verdicts.c.idea_id == idea_id, verdicts.c.version == v["version"])
                        .order_by(verdicts.c.id.desc())
                    )
                    .mappings()
                    .first()
                )
                out.append(
                    {
                        "version": v["version"],
                        "text": v["text"],
                        "change": v["change"],
                        "request": v["request"],
                        "verdict": vd["body"] if vd else None,
                        "run_id": vd["run_id"] if vd else None,
                    }
                )
        return out

    def version(self, idea_id: str, version: int | None = None) -> dict[str, Any] | None:
        vs = self.versions(idea_id)
        if not vs:
            return None
        if version is None:
            return vs[-1]
        return next((v for v in vs if v["version"] == version), None)

    def add_version(self, idea_id: str, text: str, change: str, request: dict[str, Any] | None) -> int:
        with self.engine.begin() as c:
            n = c.execute(
                select(func.coalesce(func.max(idea_versions.c.version), 0)).where(idea_versions.c.idea_id == idea_id)
            ).scalar_one()
            c.execute(
                insert(idea_versions).values(idea_id=idea_id, version=n + 1, text=text, change=change, request=request)
            )
        return int(n) + 1

    def set_request(self, idea_id: str, version: int, request: dict[str, Any]) -> None:
        with self.engine.begin() as c:
            c.execute(
                update(idea_versions)
                .where(idea_versions.c.idea_id == idea_id, idea_versions.c.version == version)
                .values(request=request)
            )

    # ------------------------------------------------------------ verdicts
    def save_verdict(self, idea_id: str, version: int, run_id: str, v: dict[str, Any]) -> int:
        with self.engine.begin() as c:
            existing = c.execute(
                select(verdicts.c.id).where(
                    verdicts.c.idea_id == idea_id, verdicts.c.version == version, verdicts.c.run_id == run_id
                )
            ).scalar()
            if existing:
                return int(existing)
            vid = c.execute(
                insert(verdicts).values(
                    idea_id=idea_id,
                    version=version,
                    run_id=run_id,
                    verdict=v["verdict"],
                    stability=v.get("stability", "STABLE"),
                    score=v.get("score"),
                    confidence=v.get("confidence", 0.0),
                    body=v,
                )
            ).inserted_primary_key[0]
            for s in v.get("scores", []) or []:
                c.execute(
                    insert(dimension_scores).values(
                        verdict_id=vid,
                        dimension=s["dimension"],
                        score=s.get("score"),
                        conf=s.get("confidence", 0.0),
                        evidence=s.get("evidence_ids", []),
                    )
                )
        return int(vid)

    def latest_verdict(self, idea_id: str, conn: Any = None) -> dict[str, Any] | None:
        q = (
            select(verdicts)
            .where(verdicts.c.idea_id == idea_id)
            .order_by(verdicts.c.version.desc(), verdicts.c.id.desc())
        )
        if conn is not None:
            row = conn.execute(q).mappings().first()
        else:
            with self.engine.connect() as c:
                row = c.execute(q).mappings().first()
        return dict(row) if row else None

    # ------------------------------------------------------------ runs, approvals, conversation
    def save_run(self, run_id: str, user_id: str, kind: str, idea_id: str | None, status: str) -> None:
        with self.engine.begin() as c:
            if c.execute(select(runs.c.id).where(runs.c.id == run_id)).scalar():
                c.execute(update(runs).where(runs.c.id == run_id).values(status=status))
            else:
                c.execute(insert(runs).values(id=run_id, user_id=user_id, kind=kind, idea_id=idea_id, status=status))

    def run_row(self, run_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            row = c.execute(select(runs).where(runs.c.id == run_id)).mappings().first()
        return dict(row) if row else None

    def finish_run(self, run_id: str, status: str, result: dict[str, Any] | None) -> bool:
        """Mark a run finished once. Returns False if it was already recorded."""
        with self.engine.begin() as c:
            row = c.execute(select(runs.c.status).where(runs.c.id == run_id)).scalar()
            if row in ("DONE", "FAILED", "CANCELLED"):
                return False
            c.execute(update(runs).where(runs.c.id == run_id).values(status=status, result=result))
        return True

    def set_run_result(self, run_id: str, result: dict[str, Any] | None) -> None:
        with self.engine.begin() as c:
            c.execute(update(runs).where(runs.c.id == run_id).values(result=result))

    def record_approval(self, run_id: str, action: str, approved: bool, cost: float | None) -> None:
        with self.engine.begin() as c:
            c.execute(
                insert(approvals).values(
                    run_id=run_id, action=action, decision="approved" if approved else "declined", cost_usd=cost
                )
            )

    def add_turn(self, idea_id: str, turn: dict[str, Any]) -> None:
        with self.engine.begin() as c:
            row = c.execute(select(conversations.c.turns).where(conversations.c.idea_id == idea_id)).scalar()
            if row is None:
                c.execute(insert(conversations).values(idea_id=idea_id, turns=[turn]))
            else:
                c.execute(update(conversations).where(conversations.c.idea_id == idea_id).values(turns=[*row, turn]))

    def turns(self, idea_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            row = c.execute(select(conversations.c.turns).where(conversations.c.idea_id == idea_id)).scalar()
        return list(row or [])
