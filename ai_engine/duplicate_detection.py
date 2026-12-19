import re
from typing import Iterable

STOPWORDS = {
    "the", "and", "for", "with", "this", "that", "from", "have", "has", "been",
    "near", "very", "area", "please", "help", "there", "their", "into", "over",
    "last", "days", "day", "here", "issue", "problem", "report", "complaint",
    "local", "public", "people", "around", "about", "because", "causing",
}


def tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{3,}", (text or "").lower())
    return {w for w in words if w not in STOPWORDS}


def bigrams(tokens: list[str]) -> set[str]:
    if len(tokens) < 2:
        return set()
    return {f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)}


def _normalize_loc(location: str) -> str:
    return re.sub(r"[^a-z0-9\s]", " ", (location or "").lower()).strip()


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def find_similar_reports(
    title: str,
    description: str,
    category: str,
    location: str,
    existing_reports: Iterable[dict],
    threshold: float = 0.28,
    exclude_report_id: int | None = None,
) -> list[dict]:
    """
    Identify potentially duplicate or related civic reports using weighted
    token Jaccard similarity, bigram overlap, category match, and location match.
    """
    query_text = f"{title} {description}"
    query_tokens = tokenize(query_text)
    raw_words = [w for w in re.findall(r"[a-z0-9]{3,}", query_text.lower()) if w not in STOPWORDS]
    query_bigrams = bigrams(raw_words)
    query_loc = _normalize_loc(location)
    query_loc_tokens = tokenize(query_loc)

    matches: list[dict] = []
    for rep in existing_reports:
        if exclude_report_id is not None and rep.get("id") == exclude_report_id:
            continue

        rep_text = f"{rep.get('title', '')} {rep.get('description', '')}"
        rep_tokens = tokenize(rep_text)
        rep_words = [w for w in re.findall(r"[a-z0-9]{3,}", rep_text.lower()) if w not in STOPWORDS]
        rep_bigrams = bigrams(rep_words)
        rep_loc_tokens = tokenize(_normalize_loc(rep.get("location", "")))

        token_sim = _jaccard(query_tokens, rep_tokens)
        bigram_sim = _jaccard(query_bigrams, rep_bigrams)
        loc_sim = _jaccard(query_loc_tokens, rep_loc_tokens)
        cat_match = 1.0 if (rep.get("category", "").lower() == (category or "").lower()) else 0.0

        score = (0.48 * token_sim) + (0.20 * bigram_sim) + (0.20 * loc_sim) + (0.12 * cat_match)
        # Boost when same category and same city/locality share core keywords
        if cat_match == 1.0 and loc_sim >= 0.35 and token_sim >= 0.14:
            score = max(score, 0.36 + (0.3 * token_sim))

        if score >= threshold:
            matches.append({
                "id": rep.get("id"),
                "complaint_code": rep.get("complaint_code", ""),
                "title": rep.get("title", ""),
                "location": rep.get("location", ""),
                "category": rep.get("category", ""),
                "status": rep.get("status", "Pending"),
                "similarity": round(min(score, 0.99), 2),
            })

    matches.sort(key=lambda x: x["similarity"], reverse=True)
    return matches[:5]
