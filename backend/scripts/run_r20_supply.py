"""Child-only R20 protocol; not an administrator entrypoint."""

import json
import sys
from dataclasses import asdict

from app.trend_collection import r20_supply_diagnostics as diagnostics
from app.trend_collection.r20_supply_cycle import RateHold
from app.trend_collection.searchapi_interest_candidate_v2 import ROOT_ORDER
from app.trend_collection.supply_adapter import SupplyBlocked
from scripts import r20_supply_roles as roles, run_auto_supply as base


def report(comparison, *, probe):
    result = {}
    for name, value in (("k1", comparison.direct), ("k2", comparison.contextual)):
        result[name] = {
            "raw_total": value.raw_total,
            "duplicate_groups": value.duplicate_groups,
            "outcomes": dict(value.outcomes),
            "keyword_statuses": dict(value.keyword_statuses),
            "eligible_by_root": {
                root: sum(item.parent_code == root for item in value.candidates)
                for root in ROOT_ORDER
            },
            "selected_count": len(value.selected),
            "pending_evidence_total": value.pending_evidence_total,
            "pending_proposed_total": value.pending_proposed_total,
            "scope_reasons": dict(value.scope_reasons),
            "direct_reasons": dict(value.direct_reasons),
            "direct_methods": dict(value.direct_methods),
            "assessed_by_hint": dict(value.assessed_by_hint),
            "multi_tag_total": value.multi_tag_total,
        }
    if probe:
        # Explicit nonpublishing diagnostic only. No raw keyword arrays.
        result["pending_evidence"] = [
            asdict(item) for item in comparison.contextual.pending_evidence
        ]
    return result


def dispatch(role, envelope):
    """The child must receive its complete envelope before entering its slot."""
    if type(envelope) is not dict or set(envelope) != {"mode", "preview"}:
        raise SupplyBlocked("R20_CHILD_INPUT_INVALID")
    mode, preview = envelope["mode"], envelope["preview"]
    if mode not in ("probe", "supply") or role not in ("collect", "write"):
        raise SupplyBlocked("R20_CHILD_INPUT_INVALID")
    # Independently check the requested mode against the protected approval.
    if base._read_r20_profile().r20_mode != mode:
        raise SupplyBlocked("R20_CHILD_MODE_MISMATCH")
    if role == "collect":
        if preview is not None:
            raise SupplyBlocked("R20_CHILD_INPUT_INVALID")
        result = roles.collect_role()
        if type(result) is RateHold:
            return {"status": "RATE_LIMITED",
                    "retry_not_before": result.retry_not_before}
        return {"status": "COLLECTED", "preview": result.preview,
                "report": report(result.comparison, probe=mode == "probe")}
    if type(preview) is not dict:
        raise SupplyBlocked("R20_CHILD_INPUT_INVALID")
    failure = {}
    result = roles.write_role(preview, failure=failure)
    if type(result) is RateHold:
        return {"status": "RATE_LIMITED",
                "retry_not_before": result.retry_not_before}
    verified, outcomes = result
    output = {"status": "VERIFIED", "outcomes": outcomes,
              "report": report(verified.comparison, probe=mode == "probe")}
    if failure:
        output["failure"] = diagnostics.validate_diagnostic(failure)
    return output


def main():
    stage = "CHILD_INPUT"
    role = sys.argv[1] if len(sys.argv) == 2 else None
    try:
        if len(sys.argv) != 2:
            raise SupplyBlocked("R20_CHILD_INPUT_INVALID")
        data = base._json(base._bounded(sys.stdin.buffer))
        stage = "CHILD_EXECUTION"
        output = dispatch(sys.argv[1], data)
        stage = "CHILD_OUTPUT"
        encoded = json.dumps(output, ensure_ascii=False, allow_nan=False).encode()
        if len(encoded) > base.MAX_INPUT:
            raise SupplyBlocked("R20_CHILD_OUTPUT_INVALID")
        sys.stdout.buffer.write(encoded)
        return 0
    except Exception as exc:
        # Unknown result: parent leaves its reservation pending. Never emit
        # exceptions, credentials, raw provider bodies or unapproved previews.
        failure = diagnostics.diagnostic(exc, stage, role)
        print(json.dumps({"status": "HOLD", "failure": failure}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
