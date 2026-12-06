"""Bounded role-local Explore counts; no publication or execution authority."""

from dataclasses import dataclass, fields

STAGES = frozenset({
    "APPROVAL", "CLIENT_SETUP", "PREVIEW", "DISCOVERY", "CLASSIFICATION",
    "EVIDENCE", "WIKIDATA", "IGDB", "PROJECTION", "WRITE", "COMPLETE",
})


@dataclass(slots=True)
class ExploreDiagnostics:
    stage: str = "APPROVAL"
    discovered: int = 0
    invalid_rows: int = 0
    duplicate_rows: int = 0
    identity_conflict: int = 0
    classification_rejected: int = 0
    classification_generic: int = 0
    classification_root_conflict: int = 0
    classification_game_series: int = 0
    classification_unknown_type: int = 0
    evidence_attempted: int = 0
    rising_attempted: int = 0
    top_attempted: int = 0
    identity_rejected: int = 0
    identity_invalid_entity: int = 0
    identity_id_mismatch: int = 0
    identity_name_mismatch: int = 0
    identity_lookup_rejected: int = 0
    category_rejected: int = 0
    category_claim_rejected: int = 0
    category_mapping_unknown: int = 0
    category_mapping_conflict: int = 0
    category_mapping_mismatch: int = 0
    category_content_rejected: int = 0
    category_industry_rejected: int = 0
    category_portal_rejected: int = 0
    game_policy_rejected: int = 0
    game_type_rejected: int = 0
    game_binding_rejected: int = 0
    game_budget_rejected: int = 0
    game_response_rejected: int = 0
    game_metadata_rejected: int = 0
    entity_collision: int = 0
    writer_mismatch: int = 0
    eligible: int = 0
    elapsed_ms: int = 0
    wikidata_http_attempts: int = 0
    wikidata_rate_phase: str = "NONE"
    wikidata_rate_reason: str = "NONE"
    wikidata_http_status: int | None = None
    wikidata_retry_after_seconds: int | None = None


def validate_diagnostics(raw):
    """Validate the stderr record independently of the protected result."""
    names = {field.name for field in fields(ExploreDiagnostics)}
    if (type(raw) is not dict or set(raw) != names
            or type(raw["stage"]) is not str or raw["stage"] not in STAGES):
        raise ValueError("DIAGNOSTIC_INVALID")
    limits = {
        "elapsed_ms": 300_000, "evidence_attempted": 8,
        "rising_attempted": 6, "top_attempted": 8,
        "eligible": 5, "writer_mismatch": 5,
        "identity_rejected": 8, "category_rejected": 8,
        "game_policy_rejected": 8, "entity_collision": 5,
    }
    breakdowns = {
        "classification_rejected": (
            "classification_generic",
            "classification_root_conflict",
            "classification_game_series",
            "classification_unknown_type",
        ),
        "identity_rejected": (
            "identity_invalid_entity",
            "identity_id_mismatch",
            "identity_name_mismatch",
            "identity_lookup_rejected",
        ),
        "category_rejected": (
            "category_claim_rejected",
            "category_mapping_unknown",
            "category_mapping_conflict",
            "category_mapping_mismatch",
            "category_content_rejected",
            "category_industry_rejected",
            "category_portal_rejected",
        ),
        "game_policy_rejected": (
            "game_type_rejected",
            "game_binding_rejected",
            "game_budget_rejected",
            "game_response_rejected",
            "game_metadata_rejected",
        ),
    }
    for total, reasons in breakdowns.items():
        for reason in reasons:
            limits[reason] = limits.get(total, 200)
    rate_status = {
        "WIKIDATA_HTTP_429": 429, "WIKIDATA_HTTP_503": 503,
        "WIKIDATA_MAXLAG": 200,
    }
    phase, reason = raw["wikidata_rate_phase"], raw["wikidata_rate_reason"]
    status, retry = raw["wikidata_http_status"], raw["wikidata_retry_after_seconds"]
    if (type(phase) is not str or type(reason) is not str
            or phase not in {"NONE", "REVERSE_LOOKUP", "ENTITY_DETAIL"}
            or reason not in {"NONE", *rate_status}):
        raise ValueError("DIAGNOSTIC_INVALID")
    if reason == "NONE":
        if phase != "NONE" or status is not None or retry is not None:
            raise ValueError("DIAGNOSTIC_INVALID")
    elif (phase == "NONE" or type(status) is not int
          or status != rate_status[reason]
          or (retry is not None and (
              type(retry) is not int or not 0 <= retry <= 253402300799))):
        raise ValueError("DIAGNOSTIC_INVALID")
    limits["wikidata_http_attempts"] = 16
    for name in names - {
        "stage", "wikidata_rate_phase", "wikidata_rate_reason",
        "wikidata_http_status", "wikidata_retry_after_seconds",
    }:
        value = raw[name]
        if type(value) is not int or not 0 <= value <= limits.get(name, 200):
            raise ValueError("DIAGNOSTIC_INVALID")
    if (raw["wikidata_http_attempts"] > 2 * raw["evidence_attempted"]
            or (phase == "REVERSE_LOOKUP" and raw["wikidata_http_attempts"] < 1)
            or (phase == "ENTITY_DETAIL" and raw["wikidata_http_attempts"] < 2)):
        raise ValueError("DIAGNOSTIC_INVALID")
    if raw["rising_attempted"] + raw["top_attempted"] != raw["evidence_attempted"]:
        raise ValueError("DIAGNOSTIC_INVALID")
    if any(sum(raw[reason] for reason in reasons) != raw[total]
           for total, reasons in breakdowns.items()):
        raise ValueError("DIAGNOSTIC_INVALID")
    return dict(raw)
