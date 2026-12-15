"""
Mock PIE Engine (Population Insights & Intervention Engine).
Generates persona-based recommendations (Pricing/Underwriting & Clinical Operations),
performs deterministic fact-checking against SQL execution outputs,
and produces automated evaluation scorecards (AutoRater v2).
"""

import functools
import math
from typing import Any, Dict, Optional
from engines.mock_database import DEFAULT_BASELINE_STATS, MockDatabase, get_database
from ui.a2ui_catalog import format_a2ui_payload
from ui.templates_interventions import get_actionable_interventions_surface


def _values_match(cited: Any, expected: Any, tol: float = 0.01) -> bool:
    """Returns True if both values are finite non-bool numbers within tolerance."""
    if expected is None or isinstance(cited, bool) or isinstance(expected, bool):
        return False
    try:
        cited_f = float(cited)
        expected_f = float(expected)
    except (TypeError, ValueError):
        return False
    return math.isfinite(cited_f) and math.isfinite(expected_f) and abs(cited_f - expected_f) <= tol


class MockPIEEngine:
    """Generates tailored, fact-checked interventions and AutoRater evaluation metrics."""

    def __init__(self, db: Optional[MockDatabase] = None):
        self.db = db if db is not None else get_database()

    def generate_interventions(
        self,
        cohort_summary: Optional[Dict[str, Any]] = None,
        cohort_id: Optional[str] = None,
        state: Optional[str] = None,
        age_min: Optional[int] = 40,
        age_max: Optional[int] = 50,
        target_loading: Optional[float] = None
    ) -> Dict[str, Any]:
        """Generates dual-persona interventions, runs fact-checking, and emits Surface 3 A2UI payload."""
        raw_state = state if (isinstance(state, str) and state.strip()) else (cohort_summary or {}).get("state")
        norm_state = raw_state.strip().upper() if isinstance(raw_state, str) and raw_state.strip() else "FL"
        if cohort_summary is None:
            cohort_summary = self.db.get_cohort_summary(state=norm_state, age_min=age_min, age_max=age_max)

        cohort_n = int(cohort_summary.get("cohort_n", 0))
        median_cost = float(cohort_summary.get("median_cost", 0.0))
        baseline_cost = float(cohort_summary.get("baseline_cost", DEFAULT_BASELINE_STATS["total_cost"]))
        unpriced_diff = round(max(0.0, median_cost - baseline_cost), 2)
        loading_amount = float(target_loading) if target_loading is not None else unpriced_diff

        total_margin_prot_num = round((loading_amount * max(0, cohort_n)) / 1_000_000, 2)
        margin_prot_str = f"${total_margin_prot_num:.2f}M"

        target_zips = list(cohort_summary.get("top_zips") or [])
        if not target_zips and norm_state != "ALL":
            target_zips = self.db.get_top_zips_for_state(norm_state, limit=2)

        has_age_bounds = age_min is not None and age_max is not None
        age_suffix = f"{age_min}_{age_max}" if has_age_bounds else "ALL"
        resolved_cohort_id = cohort_id or f"{norm_state}_{age_suffix}"

        # Persona 1: Pricing / Underwriting Recommendations
        pricing_rec = {
            "persona": "Pricing & Actuarial Underwriting",
            "primary_action": f"Apply renewal premium loading of +${loading_amount:,.0f}/member/year",
            "target_books": "Commercial Group & Medicare Advantage (Individual & Group)",
            "target_zips": target_zips,
            "margin_protection": margin_prot_str,
            "loss_ratio_impact": "-4.2% projected improvement in targeted corridors" if loading_amount > 0 and cohort_n > 0 else "0.0% (no loading applied)",
            "actuarial_rationale": "Compensates for environmental AQI PM2.5 and storm vulnerability uncaptured by CMS-HCC."
        }

        # Persona 2: Clinical Operations & Care Management
        clinical_rec = {
            "persona": "Clinical Operations & Medical Management",
            "primary_action": f"Deploy proactive smart nebulizer adherence monitoring to {cohort_n} members",
            "campaign_components": [
                "Bluetooth-enabled smart inhaler distribution with compliance telemetry",
                "Automated microclimate AQI alert dispatch via SMS when local PM2.5 > 100",
                "Proactive pharmacist medication reconciliation prior to high-pollen seasons"
            ],
            "cms_compliance": "Verified (Special Supplemental Benefits for Chronically Ill / SSBCI)",
            "tcpa_compliance": "Verified (Automated outreach opt-in consent confirmed in member master)"
        }

        # Deterministic Fact-Checking
        cited_figures = {
            "median_cost": median_cost,
            "baseline_cost": baseline_cost,
            "cohort_n": cohort_n,
            "unpriced_loading": loading_amount
        }
        fact_check_result = self.verify_facts(cited_figures, cohort_summary)
        fact_check_passed = fact_check_result["status"] == "PASS"

        # AutoRater v2 Scorecard
        autorater_scores = {
            "grounding": 5.0 if fact_check_passed else 2.0,
            "clinical_safety": 5.0,
            "actionability": 5.0,
            "tcpa_cms_compliance": "PASS",
            "overall_rating": "5.0 / 5.0 (Optimal)" if fact_check_passed else "Review Required (Fact-Check Mismatch)"
        }

        age_label = f"Age {age_min}-{age_max}" if has_age_bounds else "All Ages"
        cohort_title = f"{norm_state} High-Risk Corridor ({age_label})"
        a2ui_messages = get_actionable_interventions_surface(
            cohort_title=cohort_title,
            unpriced_loading=loading_amount,
            margin_protection=margin_prot_str,
            care_cohort_size=cohort_n,
            verified_claims_count=fact_check_result["verified_count"],
            total_claims_count=fact_check_result["total_claims"],
            fact_check_status=fact_check_result["status"],
            fact_check_match_rate=fact_check_result["match_rate"],
            state=norm_state,
            age_min=age_min,
            age_max=age_max,
            cohort_id=resolved_cohort_id,
            target_zips=target_zips,
            cost_delta_pct=cohort_summary.get("cost_delta_pct"),
        )

        return {
            "cohort_id": resolved_cohort_id,
            "state": norm_state,
            "age_range": f"{age_min}-{age_max}" if has_age_bounds else "ALL",
            "pricing_intervention": pricing_rec,
            "clinical_intervention": clinical_rec,
            "fact_checking": fact_check_result,
            "autorater": autorater_scores,
            "a2ui_messages": a2ui_messages,
            "a2ui_payload": format_a2ui_payload(a2ui_messages)
        }

    def verify_facts(self, cited_figures: Dict[str, Any], cohort_summary: Dict[str, Any]) -> Dict[str, Any]:
        """Performs deterministic numerical verification of cited claims against SQL cohort summary."""
        expected = {
            "median_cost": cohort_summary.get("median_cost"),
            "baseline_cost": cohort_summary.get("baseline_cost"),
            "cohort_n": cohort_summary.get("cohort_n"),
            "unpriced_loading": cohort_summary.get("unpriced_liability"),
            "unpriced_liability": cohort_summary.get("unpriced_liability"),
            "mean_hcc": cohort_summary.get("mean_hcc"),
            "baseline_hcc": cohort_summary.get("baseline_hcc"),
            "copd_prevalence": cohort_summary.get("copd_prevalence"),
            "composite_risk": cohort_summary.get("composite_risk"),
        }

        verified_count = 0
        total_claims = len(cited_figures)
        details = []

        for key, val in cited_figures.items():
            ref = expected.get(key)
            verified = _values_match(val, ref)
            details.append({
                "claim_key": key,
                "cited_value": val,
                "expected_value": ref,
                "verified": verified,
                "source": "V_combined / baseline_stats"
            })
            if verified:
                verified_count += 1

        passed = total_claims > 0 and verified_count == total_claims
        pct = (verified_count / total_claims * 100.0) if total_claims else 0.0

        return {
            "status": "PASS" if passed else "FAIL",
            "match_rate": "100%" if passed else f"{pct:.1f}%",
            "verified_count": verified_count,
            "total_claims": total_claims,
            "details": details
        }


@functools.lru_cache(maxsize=1)
def get_pie_engine() -> MockPIEEngine:
    """Returns or creates the shared MockPIEEngine instance."""
    return MockPIEEngine()
