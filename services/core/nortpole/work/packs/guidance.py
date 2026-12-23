"""The house style a pack's template asks for, read from the exact pack version a
task started from (not the version that is active now)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from nortpole.work.packs.models import NortPolePackVersion


def style_for(db: Session, pack_id: str | None, version: str | None, template_id: str | None) -> str:
    if not (pack_id and version and template_id):
        return ""
    v = db.scalar(select(NortPolePackVersion).where(NortPolePackVersion.pack_id == pack_id, NortPolePackVersion.version == version))
    if v is None:
        return ""
    t = next((t for t in v.manifest.get("templates", []) if t.get("id") == template_id), None)
    return (t or {}).get("style", "") or ""


def guides_for(db: Session, pack_id: str | None, version: str | None, template_id: str | None) -> list[tuple[str, str]]:
    """The (name, body) of the guides a template uses, from the exact pack version a task started from.
    Only the guides the template names are loaded, never the pack's others."""
    if not (pack_id and version and template_id):
        return []
    v = db.scalar(select(NortPolePackVersion).where(NortPolePackVersion.pack_id == pack_id, NortPolePackVersion.version == version))
    if v is None:
        return []
    t = next((t for t in v.manifest.get("templates", []) if t.get("id") == template_id), None)
    by_id = {g.get("id"): g for g in v.manifest.get("guides", [])}
    return [(by_id[g]["name"], by_id[g]["body"]) for g in (t or {}).get("guides", []) if g in by_id]


def auto_repair_for(db: Session, pack_id: str | None, version: str | None, template_id: str | None) -> int:
    """How many automatic rounds of rewriting the template asks for, from the exact pack version a task started from."""
    if not (pack_id and version and template_id):
        return 0
    v = db.scalar(select(NortPolePackVersion).where(NortPolePackVersion.pack_id == pack_id, NortPolePackVersion.version == version))
    t = next((t for t in (v.manifest if v else {}).get("templates", []) if t.get("id") == template_id), None)
    return int((t or {}).get("auto_repair") or 0)
