from typing import Iterable

from ai_engine.duplicate_detection import find_similar_reports
from ai_engine.priority_engine import ENGINE_VERSION, compute_priority


def analyze_report(
    title: str,
    description: str,
    category: str,
    location: str,
    existing_reports: Iterable[dict] = (),
    address: str = "",
    additional_info: str = "",
    image_count: int = 0,
    has_video: bool = False,
    has_coords: bool = False,
    duration_days: int | None = None,
    people_affected: str = "dozens",
    safety_risk_flag: bool = False,
    exclude_report_id: int | None = None,
) -> dict:
    similar = find_similar_reports(
        title=title,
        description=description,
        category=category,
        location=location,
        existing_reports=existing_reports,
        exclude_report_id=exclude_report_id,
    )

    scoring = compute_priority(
        title=title,
        description=description,
        category=category,
        location=location,
        address=address,
        additional_info=additional_info,
        image_count=image_count,
        has_video=has_video,
        has_coords=has_coords,
        duration_days=duration_days,
        people_affected=people_affected,
        safety_risk_flag=safety_risk_flag,
        similar_count=len(similar),
    )

    scoring["similar_reports"] = similar
    scoring["duplicate_count"] = len(similar)
    return scoring


def build_analytics_summary(reports: list[dict]) -> dict:
    total = len(reports)
    bands = {"Critical": 0, "High": 0, "Medium": 0, "Low": 0}
    statuses: dict[str, int] = {}
    categories: dict[str, int] = {}
    locations: dict[str, int] = {}
    score_sum = 0.0

    for r in reports:
        band = r.get("ai_priority_band", "Low")
        bands[band] = bands.get(band, 0) + 1
        st = r.get("status", "Pending")
        statuses[st] = statuses.get(st, 0) + 1
        cat = r.get("category", "Other")
        categories[cat] = categories.get(cat, 0) + 1
        loc = (r.get("location", "Unknown") or "Unknown").split(",")[0].strip()
        locations[loc] = locations.get(loc, 0) + 1
        score_sum += float(r.get("ai_priority_score") or 0)

    avg_score = round(score_sum / total, 1) if total else 0.0

    highest = sorted(reports, key=lambda x: float(x.get("ai_priority_score") or 0), reverse=True)[:5]
    recent = sorted(reports, key=lambda x: x.get("created_at", ""), reverse=True)[:5]

    return {
        "engine_version": ENGINE_VERSION,
        "total_analyzed": total,
        "average_priority": avg_score,
        "bands": bands,
        "statuses": statuses,
        "categories": categories,
        "locations": dict(sorted(locations.items(), key=lambda kv: kv[1], reverse=True)[:8]),
        "highest_priority": [
            {
                "id": r["id"],
                "complaint_code": r["complaint_code"],
                "title": r["title"],
                "category": r["category"],
                "location": r["location"],
                "ai_priority_score": r["ai_priority_score"],
                "ai_priority_band": r["ai_priority_band"],
                "status": r["status"],
            }
            for r in highest
        ],
        "recently_analyzed": [
            {
                "id": r["id"],
                "complaint_code": r["complaint_code"],
                "title": r["title"],
                "category": r["category"],
                "location": r["location"],
                "ai_priority_score": r["ai_priority_score"],
                "ai_priority_band": r["ai_priority_band"],
                "status": r["status"],
                "created_at": r["created_at"],
            }
            for r in recent
        ],
    }
