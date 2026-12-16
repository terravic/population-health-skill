#!/usr/bin/env python3
"""
Interactive CLI Runner for Population Health Skill.
Simulates end-to-end user journeys for Gemini Enterprise, ADK, and A2UI harness testing.
"""

import argparse
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from engines.mock_nl2sql import get_nl2sql_engine
from engines.mock_pie import get_pie_engine
from engines.mock_pea import get_pea_engine
from ui.templates_dashboard import render_dashboard_a2ui


def print_banner(title: str):
    print("\n" + "=" * 80)
    print(f"  {title}")
    print("=" * 80 + "\n")


def _print_a2ui_preview(payload: str, limit: int = 800):
    print(payload[:limit] + "\n... [truncated A2UI payload] ...\n</a2ui-json>\n")


def run_cuj_1():
    """Executes CUJ 1: Executive Dashboard & Geospatial Exploration."""
    print_banner("CUJ 1: Executive Dashboard & Geospatial Exploration")

    print(">>> [User Intent]: 'Open the executive population health overview.'")
    print(">>> [Skill Action]: Emitting Surface 1 (A2UI Executive Dashboard)...")
    _print_a2ui_preview(render_dashboard_a2ui())

    print("-" * 80)
    print(">>> [User Action]: Clicks '[Drilldown: Florida Hot Spot (Age 40-50)]'")
    print(">>> [Skill Action]: NL2SQL engine executing safe SQL against V_combined...")

    nl2sql = get_nl2sql_engine()
    cohort = nl2sql.resolve_cohort("Florida members age 40 to 50", state="FL", age_min=40, age_max=50)
    summary = cohort["summary"]

    print(f"\n[SQL Generated]:\n{cohort['generated_sql']}\n")
    print(f"[Cohort Metrics (N={summary['cohort_n']})]:")
    print(f"  - Median Claims Cost: ${summary['median_cost']:,.2f} (Baseline: ${summary['baseline_cost']:,.2f} | Delta {summary['cost_delta_pct']:+.1f}%)")
    print(f"  - Clinical HCC Risk:  {summary['mean_hcc']:.2f} (Baseline: {summary['baseline_hcc']:.2f} | Delta {summary['hcc_delta_pct']:+.1f}%)")
    print(f"  - COPD Prevalence:   {summary['copd_prevalence']*100:.1f}% (Baseline: {summary['baseline_copd']*100:.1f}% | Delta {summary['copd_delta_pct']:+.1f}%)")
    print(f"  - Environmental Risk: {summary['composite_risk']:.2f} (Ref Benchmark: {summary['baseline_risk']:.2f} | Delta {summary['risk_delta_pct']:+.1f}%)")
    print(f"  - Unpriced Liability Gap: +${summary['unpriced_liability']:,.2f} / member\n")

    print(">>> [Skill Action]: Emitting Surface 2 (Cohort Comparison Card)...")
    _print_a2ui_preview(cohort["a2ui_payload"])

    print("-" * 80)
    print(">>> [User Action]: Clicks '[Generate Tailored Interventions]'")
    print(">>> [Skill Action]: PIE Engine generating dual-persona recommendations with deterministic fact-checking...")

    pie = get_pie_engine()
    interventions = pie.generate_interventions(cohort_summary=summary, state="FL", age_min=40, age_max=50)

    print("\n[Pricing / Underwriting Recommendation]:")
    print(f"  - Action: {interventions['pricing_intervention']['primary_action']}")
    print(f"  - Target ZIPs: {interventions['pricing_intervention']['target_zips']}")
    print(f"  - Margin Protection: {interventions['pricing_intervention']['margin_protection']}")

    print("\n[Clinical Operations Recommendation]:")
    print(f"  - Action: {interventions['clinical_intervention']['primary_action']}")
    print(f"  - Compliance: {interventions['clinical_intervention']['tcpa_compliance']}")

    print("\n[Deterministic Fact-Check Verification]:")
    print(f"  - Status: {interventions['fact_checking']['status']} ({interventions['fact_checking']['match_rate']})")
    print(f"  - Verified {interventions['fact_checking']['verified_count']}/{interventions['fact_checking']['total_claims']} numerical claims against SQLite view V_combined.")

    print("\n[AutoRater Scorecard]:")
    print(f"  - Grounding: {interventions['autorater']['grounding']}/5.0 | Safety: {interventions['autorater']['clinical_safety']}/5.0 | Rating: {interventions['autorater']['overall_rating']}")

    print("\n>>> [Skill Action]: Emitting Surface 3 (Actionable Interventions Card)...")
    _print_a2ui_preview(interventions["a2ui_payload"])


def run_cuj_2():
    """Executes CUJ 2: Actuarial Data Enrichment & HITL Staging Journey."""
    print_banner("CUJ 2: Actuarial Data Enrichment (Setup Phase)")

    query = "Help me find non-clinical ZIP-level drivers of cost not captured by HCC"
    print(f">>> [User Intent]: '{query}'")
    print(">>> [Skill Action]: PQA and PEA engines executing S1-S3 enrichment pipeline...")

    pea = get_pea_engine()
    enrichment = pea.run_enrichment_pipeline(query)

    print("\n[Proxy Quality Assessment (PQA) Results]:")
    for candidate in enrichment["intake"]["candidates"]:
        print(f"  - Candidate: {candidate['name']} (Target: {candidate['target_domain']} | Signal Score: {candidate['initial_relevance_score']})")

    print("\n[Actuarial Statistical Validation (PEA S1-S3 Gates)]:")
    print(f"  - S1 Semantic Clustering: {enrichment['s1']['status']} (Silhouette Score: {enrichment['s1']['silhouette_score']})")
    print(f"  - S2 Cost Correlation (PDI AQI): r = {enrichment['s2']['proxies'][0]['correlation_r']:.2f} (p < 0.001)")
    print(f"  - S2 Cost Correlation (Transit): r = {enrichment['s2']['proxies'][1]['correlation_r']:.2f} (p < 0.001)")
    print(f"  - S2 Combined R^2 Gain: +{enrichment['s2']['combined_r2_gain_pct']:.1f}%")
    print(f"  - S3 Staging Status: {enrichment['s3']['status']}")

    print("\n>>> [Skill Action]: Emitting Surface 4 (Actuarial HITL Approval Card)...")
    _print_a2ui_preview(enrichment["a2ui_payload"])

    print("-" * 80)
    print(">>> [User Action]: Clicks '[Approve & Commit Proxies to V_combined]'")
    print(">>> [Skill Action]: Committing proxies to database view and refreshing schema...")

    commit_result = pea.commit_approval(["PDI_AQI_PM25_Proxy", "Structural_Transit_Barrier_Proxy"])
    print(f"\n[Commit Result]: {commit_result['message']}")
    print(f"Status: {commit_result['status']} | Enriched View: {commit_result['view']}\n")


def main():
    parser = argparse.ArgumentParser(description="Population Health Skill Interactive Runner")
    parser.add_argument("--cuj", choices=["1", "2", "all"], default="all", help="Which CUJ to execute")
    args = parser.parse_args()

    if args.cuj in ["1", "all"]:
        run_cuj_1()
    if args.cuj in ["2", "all"]:
        run_cuj_2()


if __name__ == "__main__":
    main()
