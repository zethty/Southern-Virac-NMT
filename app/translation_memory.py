import unicodedata

from app.database import get_approved_translation_candidates


def normalize_source_text(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text)
    normalized = unicodedata.normalize("NFC", normalized.casefold())
    normalized = " ".join(normalized.split())

    if normalized.endswith(".") and not normalized.endswith("..."):
        normalized = normalized[:-1].rstrip()

    return normalized


def find_approved_correction(
    source_text: str,
    source_language: str,
    target_language: str,
) -> str | None:
    normalized_source = normalize_source_text(source_text)
    if not normalized_source:
        return None

    corrections = set()
    for candidate in get_approved_translation_candidates(
        source_language,
        target_language,
    ):
        candidate_key = candidate.get("normalized_source_key")
        if not isinstance(candidate_key, str):
            candidate_key = normalize_source_text(candidate["source_text"])
        if candidate_key != normalized_source:
            continue

        correction = candidate["corrected_translation"]
        if isinstance(correction, str) and correction.strip():
            corrections.add(correction.strip())

    if len(corrections) != 1:
        return None

    return next(iter(corrections))
