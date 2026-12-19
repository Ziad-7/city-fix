"""CityOps read-only adapters over existing incident / work-order services (no mutations)."""

from __future__ import annotations

import hashlib
import json
from collections import Counter

from sqlalchemy.orm import Session

from app.helpers import now_utc
from app.logic.hotspots import cluster_points
from app.logic.overdue import hours_late, is_overdue
from app.logic.status import OPEN_STATUSES
from app.models import Category, Incident, WorkOrder

MAX_ITEMS = 20


def operations_overview(db: Session, district: str | None = None) -> dict:
    """Open incidents by category, overdue items and repeated-report clusters with record links.

    Incidents carry no district column, so this admin view is city-wide; it is labelled as such.
    """
    now = now_utc()
    cats = {c.id: c for c in db.query(Category).all()}
    rows = db.query(Incident).filter(Incident.status.in_(OPEN_STATUSES)).order_by(Incident.id).all()
    by_cat = Counter(r.category_id for r in rows)
    overdue = [
        {"incidentId": r.id, "categoryId": r.category_id, "hoursLate": hours_late(r, cats.get(r.category_id), now)}
        for r in rows
        if is_overdue(r, cats.get(r.category_id), now)
    ]
    clusters = []
    for category_id in sorted(by_cat):
        points = [
            {"id": r.id, "lat": r.lat, "lng": r.lng, "priority": r.priority_score or 0}
            for r in rows
            if r.category_id == category_id
        ]
        for cluster in cluster_points(points, 250, 2):
            clusters.append(
                {"categoryId": category_id, "count": len(cluster), "incidentIds": sorted(p["id"] for p in cluster)}
            )
    clusters.sort(key=lambda c: (-c["count"], c["categoryId"], c["incidentIds"]))
    data = {
        "scope": "city_wide",
        "openByCategory": [{"categoryId": k, "count": v} for k, v in sorted(by_cat.items())],
        "overdue": overdue[:MAX_ITEMS],
        "overdueCount": len(overdue),
        "repeatedClusters": clusters[:MAX_ITEMS],
        "openWorkOrders": db.query(WorkOrder).filter(WorkOrder.status != "done").count(),
    }
    data["fingerprint"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return data
