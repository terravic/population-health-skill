"""
Mock PEA Engine (Proxy Enrichment & Actuarial Staging).
Executes S1-S3 multi-stage validation:
- S1: Semantic similarity & clustering
- S2: Actuarial correlation & residual cost variance reduction (r=0.33, r=0.31)
- S3: Staging for HITL approval
- Emits Surface 4 A2UI payload and handles proxy commit.
"""

import functools
from typing import Any, Dict, List, Optional
from engines.mock_pqa import MockPQAEngine, get_pqa_engine
from engines.mock_database import MockDatabase, get_database
from ui.a2ui_catalog import format_a2ui_payload
from ui.templates_hitl_approval import get_hitl_approval_surface

PROXY_STAT_CATALOG: Dict[str, Dict[str, Any]] = {
    "PDI_AQI_PM25_Proxy": {
        "column": "air_quality_proxy",
        "correlation_r": 0.33,
        "p_value": 0.0001,
        "time_stability": 0.89,
        "vif": 1.18,
        "zip_values": {"33010": 0.94, "33142": 0.91, "93201": 0.89, "77012": 0.86, "45202": 0.82},
    },
    "Structural_Transit_Barrier_Proxy": {
        "column": "structural_barrier_risk",
        "correlation_r": 0.31,
        "p_value": 0.0002,
        "time_stability": 0.86,
        "vif": 1.22,
        "zip_values": {"33010": 0.88, "33142": 0.85, "93201": 0.78, "77012": 0.74, "45202": 0.68},
    },
    "Urban_Heat_Island_Vulnerability_Proxy": {
        "column": "hcc_inefficiency_score",
        "correlation_r": 0.29,
        "p_value": 0.0004,
        "time_stability": 0.84,
        "vif": 1.15,
        "zip_values": {"33010": 2.20, "33142": 2.15, "93201": 1.95, "77012": 1.82, "45202": 1.70},
    },
}

ZIP_STATE_MAP: Dict[str, str] = {
    "33010": "FL",
    "33142": "FL",
    "93201": "CA",
    "77012": "TX",
    "45202": "OH",
}


class MockPEAEngine:
    """Actuarial proxy enrichment, statistical validation, and staging pipeline."""

    def __init__(self, db: Optional[MockDatabase] = None, pqa: Optional[MockPQAEngine] = None):
        self.pqa = pqa if pqa is not None else get_pqa_engine()
        self.db = db if db is not None else get_database()

    def run_enrichment_pipeline(self, problem_statement: str = "Identify non-clinical ZIP-level drivers of cost not captured by HCC") -> Dict[str, Any]:
        """Runs S1-S3 enrichment pipeline and returns structured validation metrics."""
        intake = self.pqa.process_intake(problem_statement)

        s2_proxies = []
        for candidate in intake["candidates"]:
            candidate_name = candidate["name"]
            stats = PROXY_STAT_CATALOG.get(candidate_name)
            if stats:
                s2_proxies.append({
                    "name": candidate_name,
                    "correlation_r": stats["correlation_r"],
                    "p_value": stats["p_value"],
                    "time_stability": stats["time_stability"],
                    "vif": stats["vif"],
                })

        if not s2_proxies:
            raise ValueError("No cataloged proxy candidates matched intake results.")

        s1_results = {
            "gate": "S1",
            "status": "PASS",
            "silhouette_score": 0.72,
            "cluster_coherence": 0.88,
            "semantic_distance": 0.14,
        }
        s2_results = {
            "gate": "S2",
            "status": "PASS",
            "proxies": s2_proxies,
            "combined_r2_gain_pct": 11.4,
            "unexplained_variance_reduction_pct": 18.2,
        }
        s3_results = {
            "gate": "S3",
            "status": "READY_FOR_COMMIT",
            "hitl_required": True,
            "recommended_action": "APPROVE",
        }

        desc_by_name = {c["name"]: c.get("description", "") for c in intake["candidates"]}
        primary_proxy = s2_proxies[0]
        secondary_proxy = s2_proxies[1] if len(s2_proxies) > 1 else None
        if secondary_proxy is not None:
            secondary_kwargs = {
                "proxy_2_name": secondary_proxy["name"],
                "proxy_2_corr": secondary_proxy["correlation_r"],
                "proxy_2_stability": secondary_proxy["time_stability"],
                "proxy_2_desc": desc_by_name.get(secondary_proxy["name"]),
            }
        else:
            secondary_kwargs = {
                "proxy_2_name": None,
                "proxy_2_corr": 0.0,
                "proxy_2_stability": 0.0,
                "proxy_2_desc": None,
            }

        a2ui_messages = get_hitl_approval_surface(
            problem_statement=problem_statement,
            proxy_1_name=primary_proxy["name"],
            proxy_1_corr=primary_proxy["correlation_r"],
            proxy_1_stability=primary_proxy["time_stability"],
            proxy_1_desc=desc_by_name.get(primary_proxy["name"]),
            r2_gain=s2_results["combined_r2_gain_pct"],
            silhouette_score=s1_results["silhouette_score"],
            **secondary_kwargs,
        )

        return {
            "intake": intake,
            "s1": s1_results,
            "s2": s2_results,
            "s3": s3_results,
            "a2ui_messages": a2ui_messages,
            "a2ui_payload": format_a2ui_payload(a2ui_messages),
        }

    def commit_approval(self, proxy_names: List[str]) -> Dict[str, Any]:
        """Applies approved candidate proxies into the runtime view V_combined."""
        if not proxy_names:
            return {
                "status": "NOOP",
                "committed_count": 0,
                "committed_proxies": [],
                "view": "V_combined",
                "message": "No proxy features selected for commit."
            }

        unique_names = list(dict.fromkeys(proxy_names))
        unknown = [name for name in unique_names if name not in PROXY_STAT_CATALOG]
        if unknown:
            raise ValueError(f"Unknown proxy feature(s): {', '.join(unknown)}")

        updates_by_zip: Dict[str, Dict[str, Any]] = {}
        for name in unique_names:
            spec = PROXY_STAT_CATALOG[name]
            col = spec["column"]
            for zip_code, val in spec["zip_values"].items():
                entry = updates_by_zip.setdefault(zip_code, {"zip": zip_code, "state": ZIP_STATE_MAP[zip_code]})
                entry[col] = val

        count = self.db.commit_proxies_to_view(list(updates_by_zip.values()))
        return {
            "status": "COMMITTED",
            "committed_count": count,
            "committed_proxies": unique_names,
            "view": "V_combined",
            "message": f"Successfully committed {len(unique_names)} proxy feature(s) ({', '.join(unique_names)}) to runtime view V_combined across {count} ZIP clusters."
        }


@functools.lru_cache(maxsize=1)
def get_pea_engine() -> MockPEAEngine:
    """Returns or creates the shared MockPEAEngine instance."""
    return MockPEAEngine()
