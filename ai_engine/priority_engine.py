import re

ENGINE_VERSION = "rules-v1.0.0"

# Transparent weighted rubric summing to 1.00 (100 points)
WEIGHTS = {
    "severity": 0.24,
    "safety_risk": 0.24,
    "people_affected": 0.14,
    "duration": 0.09,
    "evidence_quality": 0.07,
    "location_importance": 0.10,
    "corroboration": 0.12,
}

CATEGORY_BASE_SEVERITY = {
    "Drainage": 0.78,
    "Roads": 0.74,
    "Water": 0.72,
    "Electricity": 0.68,
    "Sanitation": 0.58,
    "Public Infrastructure": 0.56,
    "Other": 0.45,
}

CRITICAL_KEYWORDS = {
    "sewage": 0.18, "overflow": 0.15, "overflowing": 0.16, "burst": 0.20,
    "collapse": 0.24, "collapsed": 0.24, "cave-in": 0.24, "sinkhole": 0.24,
    "open manhole": 0.26, "manhole": 0.18, "exposed wire": 0.26, "live wire": 0.28,
    "electrocution": 0.28, "sparking": 0.22, "accident": 0.20, "injury": 0.22,
    "contaminated": 0.22, "contamination": 0.22, "dirty water": 0.18,
    "major": 0.10, "severe": 0.16, "deep pothole": 0.18, "broken pipe": 0.16,
    "flood": 0.20, "waterlogging": 0.16, "blocked": 0.10, "health hazard": 0.20,
    "emergency": 0.18, "dangerous": 0.18, "hazard": 0.18, "no water": 0.18,
    "outage": 0.14, "dark": 0.10, "blackout": 0.18, "fallen pole": 0.24,
    "fallen tree": 0.18, "broken bridge": 0.26,
}

MILD_KEYWORDS = {
    "minor": -0.14, "small": -0.10, "slight": -0.12, "little": -0.08,
    "paint": -0.10, "cosmetic": -0.14, "occasionally": -0.08,
}

SAFETY_KEYWORDS = {
    "safety", "danger", "dangerous", "hazard", "accident", "crash", "skid",
    "fall", "falling", "open manhole", "manhole", "exposed wire", "live wire",
    "electric shock", "sparking", "dark", "pitch dark", "harassment", "unsafe",
    "children", "school", "elderly", "disease", "mosquito", "stagnant",
    "sewage", "toxic", "contaminated", "swerve", "injury", "injured",
}

HIGH_IMPORTANCE_LOCATIONS = {
    "hospital", "clinic", "school", "college", "university", "bus stand",
    "bus stop", "railway", "station", "market", "junction", "crossroad",
    "main road", "highway", "bridge", "flyover", "circle", "crossing",
    "temple", "park", "ward", "center", "centre", "bazaar", "chowk",
    "office", "bank", "metro", "airport", "colony",
}

PEOPLE_SCALE = {
    "few": 0.30,
    "dozens": 0.60,
    "hundreds": 0.85,
    "thousands": 0.98,
}


def band_for_score(score: float) -> str:
    if score >= 90:
        return "Critical"
    if score >= 75:
        return "High"
    if score >= 50:
        return "Medium"
    return "Low"


def _extract_duration_days(text: str, explicit_days: int | None) -> int:
    if explicit_days is not None and explicit_days > 0:
        return min(int(explicit_days), 365)
    t = (text or "").lower()
    m_weeks = re.search(r"(\d+)\s*week", t)
    if m_weeks:
        return min(int(m_weeks.group(1)) * 7, 365)
    m_months = re.search(r"(\d+)\s*month", t)
    if m_months:
        return min(int(m_months.group(1)) * 30, 365)
    m_days = re.search(r"(\d+)\s*day", t)
    if m_days:
        return min(int(m_days.group(1)), 365)
    word_nums = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "ten": 10}
    for word, val in word_nums.items():
        if f"{word} day" in t:
            return val
    return 2


def compute_priority(
    title: str,
    description: str,
    category: str,
    location: str,
    address: str = "",
    additional_info: str = "",
    image_count: int = 0,
    has_video: bool = False,
    has_coords: bool = False,
    duration_days: int | None = None,
    people_affected: str = "dozens",
    safety_risk_flag: bool = False,
    similar_count: int = 0,
) -> dict:
    """
    Evaluate a civic report across 7 transparent parameters and return
    a 0-100 urgency score, classification band, signal breakdown, and
    human-readable reasoning.
    """
    text = f"{title} {description} {additional_info}".lower()
    loc_text = f"{location} {address} {additional_info}".lower()
    reasons: list[str] = []

    # 1. Severity of the problem
    severity = CATEGORY_BASE_SEVERITY.get(category, 0.50)
    matched_crit: list[str] = []
    for kw, delta in CRITICAL_KEYWORDS.items():
        if kw in text:
            severity += delta
            matched_crit.append(kw)
    for kw, delta in MILD_KEYWORDS.items():
        if kw in text:
            severity += delta
    severity = max(0.18, min(1.0, severity))
    if matched_crit:
        top_kws = ", ".join(matched_crit[:3])
        reasons.append(f"High severity indicators detected in description ({top_kws}).")
    elif severity >= 0.70:
        reasons.append(f"Category '{category}' carries elevated baseline civic severity.")
    else:
        reasons.append(f"Moderate/routine severity profile for '{category}' issue.")

    # 2. Potential public safety risk
    safety_hits = [kw for kw in SAFETY_KEYWORDS if kw in text]
    safety_score = 0.28 + (0.14 * min(len(safety_hits), 4))
    if safety_risk_flag:
        safety_score = max(safety_score, 0.86)
        reasons.append("Reporter flagged an active public safety concern.")
    if safety_hits:
        safety_score = min(1.0, safety_score)
        if not safety_risk_flag:
            reasons.append(f"Potential public safety/health risk ({', '.join(safety_hits[:2])}).")
    safety_score = max(0.15, min(1.0, safety_score))

    # 3. Number of people potentially affected
    people_key = (people_affected or "dozens").lower()
    people_score = PEOPLE_SCALE.get(people_key, 0.60)
    if any(w in text for w in ("entire street", "whole colony", "entire ward", "hundreds", "thousands", "school", "hospital", "main road", "busy")):
        people_score = max(people_score, 0.88)
    if people_score >= 0.85:
        reasons.append("Likely affects a large number of residents or daily commuters.")

    # 4. Duration of the problem
    eff_days = _extract_duration_days(text, duration_days)
    if eff_days >= 14:
        duration_score = 0.96
        reasons.append(f"Unresolved for approximately {eff_days} days (chronic disruption).")
    elif eff_days >= 7:
        duration_score = 0.80
        reasons.append(f"Issue reported as ongoing for roughly {eff_days} days.")
    elif eff_days >= 4:
        duration_score = 0.64
    elif eff_days >= 2:
        duration_score = 0.45
    else:
        duration_score = 0.28

    # 5. Evidence quality (metadata only — never claims video content understanding!)
    evidence_score = 0.25
    if image_count >= 2:
        evidence_score += 0.35
    elif image_count == 1:
        evidence_score += 0.24
    if has_video:
        evidence_score += 0.22
    if has_coords:
        evidence_score += 0.12
    if len((description or "").strip()) >= 80:
        evidence_score += 0.08
    evidence_score = min(1.0, evidence_score)
    if image_count > 0 or has_video:
        ev_parts = []
        if image_count > 0:
            ev_parts.append(f"{image_count} photo(s)")
        if has_video:
            ev_parts.append("1 video attachment (metadata only, pending human review)")
        reasons.append(f"Supporting evidence attached: {', '.join(ev_parts)}.")

    # 6. Location & public importance
    loc_hits = [kw for kw in HIGH_IMPORTANCE_LOCATIONS if kw in loc_text or kw in text]
    loc_score = 0.42 + (0.18 * min(len(loc_hits), 3))
    loc_score = min(1.0, loc_score)
    if loc_hits:
        reasons.append(f"Located near high-importance public landmark ({', '.join(loc_hits[:2])}).")

    # 7. Corroboration / multiple independent reports
    if similar_count >= 3:
        corr_score = 1.0
        reasons.append(f"{similar_count} similar independent report(s) detected in this area.")
    elif similar_count == 2:
        corr_score = 0.80
        reasons.append("2 similar independent reports detected — elevated corroboration.")
    elif similar_count == 1:
        corr_score = 0.56
        reasons.append("1 similar report found in the database for potential cross-check.")
    else:
        corr_score = 0.22

    signals = {
        "severity": {
            "label": "Issue Severity",
            "score": round(severity, 2),
            "weight": WEIGHTS["severity"],
            "contribution": round(severity * WEIGHTS["severity"] * 100, 1),
        },
        "safety_risk": {
            "label": "Public Safety Risk",
            "score": round(safety_score, 2),
            "weight": WEIGHTS["safety_risk"],
            "contribution": round(safety_score * WEIGHTS["safety_risk"] * 100, 1),
        },
        "people_affected": {
            "label": "People Affected",
            "score": round(people_score, 2),
            "weight": WEIGHTS["people_affected"],
            "contribution": round(people_score * WEIGHTS["people_affected"] * 100, 1),
        },
        "duration": {
            "label": "Duration Unresolved",
            "score": round(duration_score, 2),
            "weight": WEIGHTS["duration"],
            "contribution": round(duration_score * WEIGHTS["duration"] * 100, 1),
        },
        "evidence_quality": {
            "label": "Evidence Completeness",
            "score": round(evidence_score, 2),
            "weight": WEIGHTS["evidence_quality"],
            "contribution": round(evidence_score * WEIGHTS["evidence_quality"] * 100, 1),
        },
        "location_importance": {
            "label": "Location Importance",
            "score": round(loc_score, 2),
            "weight": WEIGHTS["location_importance"],
            "contribution": round(loc_score * WEIGHTS["location_importance"] * 100, 1),
        },
        "corroboration": {
            "label": "Independent Reports",
            "score": round(corr_score, 2),
            "weight": WEIGHTS["corroboration"],
            "contribution": round(corr_score * WEIGHTS["corroboration"] * 100, 1),
        },
    }

    total_score = sum(s["contribution"] for s in signals.values())
    total_score = round(max(5.0, min(99.0, total_score)), 1)
    band = band_for_score(total_score)

    return {
        "engine_version": ENGINE_VERSION,
        "priority_score": total_score,
        "priority_band": band,
        "estimated_duration_days": eff_days,
        "signals": signals,
        "reasons": reasons[:6],
        "disclaimer": (
            "AI priority represents estimated urgency for triage support only — "
            "not popularity, guaranteed authenticity, or automated video understanding. "
            "All reports remain open for human verification."
        ),
    }
