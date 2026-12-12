"""Lead score: the sum of finding points, capped at 100."""

from .findings import MAX_SCORE


def score_findings(findings):
    """Accepts objects or dicts with a `points` value."""
    total = 0
    for f in findings:
        points = f["points"] if isinstance(f, dict) else f.points
        total += int(points or 0)
    return min(total, MAX_SCORE)


def score_band(score):
    if score >= 50:
        return "hot"
    if score >= 25:
        return "warm"
    return "cold"
