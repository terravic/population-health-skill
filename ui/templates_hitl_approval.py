"""
Surface 4: Actuarial Staging & Human-in-the-Loop (HITL) Approval Card.
Displays proposed proxy validation metrics for data scientists and actuaries:
- Candidate Proxy 1: PDI_AQI_PM25_Proxy (r=0.33, p<0.001, Stability=0.89)
- Candidate Proxy 2: Structural_Transit_Barrier_Proxy (r=0.31, p<0.001, Stability=0.86)
- S1-S3 Quality Gates: PASS (Silhouette=0.72, Out-of-sample R^2 gain=+11.4%)
- Interactive Actions: [Approve & Commit Proxy] and [Reject Candidate]
"""

from typing import Any, Dict, List, Optional
from ui.a2ui_catalog import (
    build_surface,
    make_text,
    make_column,
    make_row,
    make_card,
    make_labeled_button,
    make_stat_tile,
    format_a2ui_payload,
)


def _make_proxy_row(
    index: int,
    name: str,
    desc: str,
    corr: float,
    stability: float,
) -> List[Dict[str, Any]]:
    """Builds the 7-component evaluation row for a candidate actuarial proxy."""
    prefix = f"p{index}"
    return [
        make_row(f"proxy_row_{index}", [f"{prefix}_name_col", f"{prefix}_stats_col"], distribution="spaceBetween"),
        make_column(f"{prefix}_name_col", [f"{prefix}_title", f"{prefix}_desc"]),
        make_text(f"{prefix}_title", f"{index}. {name}", usage_hint="body"),
        make_text(f"{prefix}_desc", desc, usage_hint="caption"),
        make_column(f"{prefix}_stats_col", [f"{prefix}_corr_txt", f"{prefix}_stab_txt"]),
        make_text(f"{prefix}_corr_txt", f"Correlation r = {corr:.2f} (p < 0.001)", usage_hint="callout"),
        make_text(f"{prefix}_stab_txt", f"Time Stability: {stability*100:.0f}%", usage_hint="caption"),
    ]


def get_hitl_approval_surface(
    problem_statement: str = "Identify non-clinical ZIP-level drivers of cost residual not captured by CMS-HCC",
    proxy_1_name: str = "PDI_AQI_PM25_Proxy",
    proxy_1_corr: float = 0.33,
    proxy_1_stability: float = 0.89,
    proxy_2_name: Optional[str] = "Structural_Transit_Barrier_Proxy",
    proxy_2_corr: float = 0.31,
    proxy_2_stability: float = 0.86,
    r2_gain: float = 11.4,
    silhouette_score: float = 0.72,
    proxy_1_desc: Optional[str] = None,
    proxy_2_desc: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Builds A2UI v0.8 message array for Surface 4 (Actuarial HITL Approval Card)."""
    surface_id = "actuarial-hitl-approval"
    root_id = "hitl_root"

    proxy_specs = [
        (
            proxy_1_name,
            proxy_1_desc or "Microclimate EPA PM2.5 particulate concentration index",
            proxy_1_corr,
            proxy_1_stability,
        ),
    ]
    if proxy_2_name:
        proxy_specs.append((
            proxy_2_name,
            proxy_2_desc or "Public transit desert & geographic care access impedance",
            proxy_2_corr,
            proxy_2_stability,
        ))
    has_second = len(proxy_specs) > 1
    staged_proxies = [spec[0] for spec in proxy_specs]
    eval_children = ["eval_title"] + [f"proxy_row_{i}" for i in range(1, len(proxy_specs) + 1)]
    proxy_rows: List[Dict[str, Any]] = []
    for idx, (name, desc, corr, stability) in enumerate(proxy_specs, 1):
        proxy_rows.extend(_make_proxy_row(idx, name, desc, corr, stability))
    subject = (
        "Both candidate proxies significantly reduce"
        if has_second
        else "The candidate proxy significantly reduces"
    )
    qg_summary_text = (
        f"Actuarial Bar: {subject} unexplained cost variance without introducing "
        "collinearity with existing clinical variables."
    )

    components = [
        # Root Layout
        make_column(
            "hitl_root",
            [
                "hitl_hdr_card",
                "problem_spec_card",
                "proxy_eval_card",
                "quality_gates_card",
                "hitl_action_card"
            ],
            alignment="start"
        ),

        # Header Card
        make_card("hitl_hdr_card", "hitl_hdr_col", elevation=1),
        make_column("hitl_hdr_col", ["hitl_hdr_title", "hitl_hdr_sub"]),
        make_text("hitl_hdr_title", "Actuarial Data Scientist Staging & Approval (HITL-1 / HITL-2)", usage_hint="h2"),
        make_text(
            "hitl_hdr_sub",
            "Proxy Quality Assessment (PQA) & Proxy Enrichment Engine (PEA) Pipeline",
            usage_hint="caption"
        ),

        # Problem Specification Card
        make_card("problem_spec_card", "prob_col", elevation=1),
        make_column("prob_col", ["prob_label", "prob_text"]),
        make_text("prob_label", "Target Actuarial Problem Statement:", usage_hint="caption"),
        make_text("prob_text", f"\"{problem_statement}\"", usage_hint="body"),

        # Proxy Evaluation Card
        make_card("proxy_eval_card", "eval_col", elevation=2),
        make_column("eval_col", eval_children),
        make_text("eval_title", "Candidate Actuarial Proxies Evaluated", usage_hint="h3"),

        # Candidate Proxy Rows
        *proxy_rows,

        # Quality Gates Card (S1-S3)
        make_card("quality_gates_card", "qg_col", elevation=1),
        make_column("qg_col", ["qg_title", "qg_row", "qg_summary"]),
        make_text("qg_title", "PEA S1–S3 Validation & Accuracy Bar Gates", usage_hint="h3"),
        make_row("qg_row", ["qg_s1", "qg_s2", "qg_s3"], distribution="spaceEvenly"),
        *make_stat_tile("qg_s1", "qg_s1_lbl", "qg_s1_val", "S1 Semantic Similarity", f"PASS (Sil: {silhouette_score:.2f})", value_usage_hint="callout"),
        *make_stat_tile("qg_s2", "qg_s2_lbl", "qg_s2_val", "S2 R² Residual Gain", f"PASS (+{r2_gain:.1f}%)", value_usage_hint="callout"),
        *make_stat_tile("qg_s3", "qg_s3_lbl", "qg_s3_val", "S3 Staging Readiness", "READY FOR COMMIT", value_usage_hint="callout"),
        make_text(
            "qg_summary",
            qg_summary_text,
            usage_hint="caption"
        ),

        # Interactive Decision Actions Card
        make_card("hitl_action_card", "hitl_act_col", elevation=2),
        make_column("hitl_act_col", ["hitl_prompt", "hitl_btn_row"]),
        make_text("hitl_prompt", "Human-in-the-Loop Actuarial Approval Decision:", usage_hint="caption"),
        make_row("hitl_btn_row", ["btn_approve", "btn_reject", "btn_return_dash"], distribution="start"),
        *make_labeled_button(
            "btn_approve",
            "btn_app_txt",
            "Approve & Commit Proxies to V_combined",
            action_name="approve_proxy_staging",
            action_context={
                "proxies": staged_proxies,
                "target_view": "V_combined",
                "status": "APPROVED"
            },
            primary=True,
        ),
        *make_labeled_button(
            "btn_reject",
            "btn_rej_txt",
            "Reject Candidate",
            action_name="reject_proxy_staging",
            action_context={
                "proxies": staged_proxies,
                "status": "REJECTED"
            },
        ),
        *make_labeled_button(
            "btn_return_dash",
            "btn_ret_txt",
            "Executive Overview",
            action_name="get_dashboard",
            action_context={},
        ),
    ]

    return build_surface(surface_id, root_id, components)


def render_hitl_approval_a2ui(**kwargs) -> str:
    """Returns the formatted <a2ui-json> string for the HITL Approval Card."""
    return format_a2ui_payload(get_hitl_approval_surface(**kwargs))
