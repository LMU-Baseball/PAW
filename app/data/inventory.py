"""Team equipment inventory (2026-12-10 meeting): Item / Qty / Condition /
Qty Needed, kept by the coaches on /dash/inventory/. Coaches enter and edit
every row through that page; nothing is seeded.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from app.extensions import db

CONDITIONS = ("New", "Good", "Fair", "Poor", "Replace")


class InventoryItem(db.Model):
    __tablename__ = "inventory_items"

    id = db.Column(db.Integer, primary_key=True)
    item = db.Column(db.String(255), nullable=False)
    qty = db.Column(db.Integer)
    condition = db.Column(db.String(32))
    qty_needed = db.Column(db.Integer)
    updated_at = db.Column(db.DateTime)
    updated_by = db.Column(db.Integer)


def _count(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(n):
        return None
    return max(0, int(round(n)))


def _condition(value) -> str | None:
    value = (value or "").strip()
    return value if value in CONDITIONS else None


def list_items() -> list[dict]:
    rows = InventoryItem.query.order_by(db.func.lower(InventoryItem.item),
                                        InventoryItem.id).all()
    return [{"id": r.id, "item": r.item, "qty": r.qty, "condition": r.condition,
             "qty_needed": r.qty_needed} for r in rows]


def save_items(rows: list[dict], loaded_ids, updated_by: int | None = None) -> dict:
    """Apply a coach's saved grid: rows with an id are updated, rows without one
    are added, and rows in `loaded_ids` (what their grid was showing) that are
    gone from `rows` were deleted. Only loaded rows can be deleted, so a row
    another coach added meanwhile survives this save. A row with no item name
    is skipped (an existing one keeps its old values)."""
    existing = {r.id: r for r in InventoryItem.query.all()}
    kept: set[int] = set()
    added = changed = 0
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for row in rows or []:
        rid = row.get("id")
        if rid in existing:
            kept.add(rid)
        name = " ".join(str(row.get("item") or "").split())[:255]
        if not name:
            continue
        values = {"item": name, "qty": _count(row.get("qty")),
                  "condition": _condition(row.get("condition")),
                  "qty_needed": _count(row.get("qty_needed"))}
        record = existing.get(rid)
        if record is None:
            db.session.add(InventoryItem(**values, updated_at=now, updated_by=updated_by))
            added += 1
        elif any(getattr(record, k) != v for k, v in values.items()):
            for k, v in values.items():
                setattr(record, k, v)
            record.updated_at, record.updated_by = now, updated_by
            changed += 1
    loaded = {int(i) for i in loaded_ids or [] if i is not None}
    removed = [r for rid, r in existing.items() if rid in loaded and rid not in kept]
    for record in removed:
        db.session.delete(record)
    db.session.commit()
    return {"added": added, "changed": changed, "removed": len(removed)}
