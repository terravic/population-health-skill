"""
Vega-Lite JSON specifications for interactive visualizations:
1. US State Choropleth Risk Heat Map (embedded local GeoJSON boundaries)
2. Cohort vs Baseline Comparison Grouped Bar Chart
3. Cost vs HCC Clinical Risk Disparity Scatter / Bubble Chart (embedded local data)
"""

import functools
import json
import os
from typing import Any, Dict, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")


@functools.lru_cache(maxsize=1)
def _read_us_states_geojson_text() -> str:
    path = os.path.join(DATA_DIR, "us-states.json")
    with open(path, encoding="utf-8-sig") as f:
        return f.read()


def _load_local_us_states_geojson() -> Dict[str, Any]:
    # Re-parse cached JSON text so each caller gets an isolated dict (~3x faster than copy.deepcopy)
    return json.loads(_read_us_states_geojson_text())


def _risk_tier(risk: float) -> str:
    if risk >= 0.75:
        return "High Risk"
    if risk >= 0.55:
        return "Medium-High"
    if risk >= 0.35:
        return "Moderate"
    return "Low Risk"


def get_us_choropleth_vega_spec(db: Optional[Any] = None) -> Dict[str, Any]:
    """Returns self-contained Vega-Lite spec for US State Choropleth Risk Map using local GeoJSON."""
    if db is None:
        from engines.mock_database import get_database
        db = get_database()

    rows = db.fetch_tuples(
        """
        SELECT m.state, m.state_fips, ROUND(AVG(g.composite_environmental_risk), 2) AS risk
        FROM members m
        INNER JOIN geo_pdi g ON m.zip = g.zip
        WHERE g.composite_environmental_risk IS NOT NULL
        GROUP BY m.state, m.state_fips;
        """
    )
    risk_values = [
        {"fips": state_fips, "state": state, "risk": risk, "tier": _risk_tier(risk)}
        for state, state_fips, risk in rows
    ]
    us_states_geojson = _load_local_us_states_geojson()

    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "width": 750,
        "height": 450,
        "background": "#0f172a",
        "title": {
            "text": "Population Health US Environmental Risk Heat Map",
            "subtitle": "Composite Non-Clinical Exposure Index (AQI PM2.5 + Pollen + Transit Barrier)",
            "color": "#f8fafc",
            "subtitleColor": "#94a3b8"
        },
        "projection": {"type": "albersUsa"},
        "data": {
            "values": us_states_geojson,
            "format": {"type": "json", "property": "features"}
        },
        "transform": [
            {
                "lookup": "id",
                "from": {
                    "data": {"values": risk_values},
                    "key": "fips",
                    "fields": ["state", "risk", "tier"]
                }
            }
        ],
        "mark": {"type": "geoshape", "stroke": "#334155", "strokeWidth": 1.2},
        "encoding": {
            "color": {
                "field": "risk",
                "type": "quantitative",
                "scale": {
                    "range": ["#ffffb2", "#fecc5c", "#fd8d3c", "#f03b20", "#bd0026", "#800026"],
                    "domain": [0.0, 1.0]
                },
                "legend": {
                    "title": "Environmental Risk Index",
                    "labelColor": "#cbd5e1",
                    "titleColor": "#f8fafc",
                    "orient": "bottom-right"
                }
            },
            "tooltip": [
                {"field": "state", "type": "nominal", "title": "State"},
                {"field": "risk", "type": "quantitative", "title": "Composite Risk", "format": ".2f"},
                {"field": "tier", "type": "nominal", "title": "Risk Tier"}
            ]
        }
    }


def get_cohort_comparison_vega_spec(
    cohort_cost: float = 12465.14,
    baseline_cost: float = 9080.0,
    cohort_hcc: float = 0.96,
    baseline_hcc: float = 1.10,
    cohort_label: str = "FL 40-50 Cohort"
) -> Dict[str, Any]:
    """Returns Vega-Lite spec for Cohort vs Baseline Disparity."""
    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "width": 450,
        "height": 260,
        "background": "#1e293b",
        "title": {
            "text": f"{cohort_label} vs Population Baseline",
            "color": "#f8fafc"
        },
        "data": {
            "values": [
                {"Metric": "Median Claims Cost ($)", "Group": cohort_label, "Value": cohort_cost},
                {"Metric": "Median Claims Cost ($)", "Group": "Population Baseline", "Value": baseline_cost},
                {"Metric": "Clinical HCC Score (x10k)", "Group": cohort_label, "Value": cohort_hcc * 10000},
                {"Metric": "Clinical HCC Score (x10k)", "Group": "Population Baseline", "Value": baseline_hcc * 10000}
            ]
        },
        "mark": {"type": "bar", "cornerRadiusEnd": 4},
        "encoding": {
            "x": {"field": "Metric", "type": "nominal", "axis": {"labelColor": "#cbd5e1", "title": None}},
            "y": {"field": "Value", "type": "quantitative", "axis": {"labelColor": "#cbd5e1", "gridColor": "#334155"}},
            "xOffset": {"field": "Group"},
            "color": {
                "field": "Group",
                "type": "nominal",
                "scale": {"range": ["#ef4444", "#38bdf8"]},
                "legend": {"labelColor": "#cbd5e1", "titleColor": "#f8fafc"}
            },
            "tooltip": [
                {"field": "Group", "type": "nominal"},
                {"field": "Metric", "type": "nominal"},
                {"field": "Value", "type": "quantitative"}
            ]
        }
    }


def get_cost_vs_hcc_scatter_spec(db: Optional[Any] = None, sample_size: int = 500) -> Dict[str, Any]:
    """Returns self-contained Vega-Lite spec for Claims Cost vs HCC Risk Score scatter chart."""
    if db is None:
        from engines.mock_database import get_database
        db = get_database()

    raw_rows = db.fetch_tuples(
        """
        SELECT member_id, state, zip, hcc_score, total_cost
        FROM members
        ORDER BY member_id
        LIMIT ?;
        """,
        (max(1, int(sample_size)),),
    )
    rows = [
        {
            "member_id": member_id,
            "state": state,
            "zip": zip_code,
            "hcc_score": hcc_score,
            "total_cost": total_cost,
        }
        for member_id, state, zip_code, hcc_score, total_cost in raw_rows
    ]

    return {
        "$schema": "https://vega.github.io/schema/vega-lite/v5.json",
        "width": 450,
        "height": 280,
        "background": "#1e293b",
        "title": {
            "text": "Incurred Cost vs Clinical HCC Risk by Microclimate",
            "color": "#f8fafc"
        },
        "data": {
            "values": rows
        },
        "mark": {"type": "circle", "opacity": 0.75, "size": 60},
        "encoding": {
            "x": {
                "field": "hcc_score",
                "type": "quantitative",
                "title": "Clinical CMS-HCC Risk Score",
                "axis": {"labelColor": "#cbd5e1", "titleColor": "#f8fafc"}
            },
            "y": {
                "field": "total_cost",
                "type": "quantitative",
                "title": "Annual Total Incurred Claims ($)",
                "scale": {"type": "log"},
                "axis": {"labelColor": "#cbd5e1", "titleColor": "#f8fafc"}
            },
            "color": {
                "field": "state",
                "type": "nominal",
                "scale": {
                    "domain": ["FL", "CA", "TX", "OH", "NY", "VT"],
                    "range": ["#ef4444", "#f97316", "#fbbf24", "#a855f7", "#38bdf8", "#10b981"]
                },
                "legend": {"labelColor": "#cbd5e1", "titleColor": "#f8fafc"}
            },
            "tooltip": [
                {"field": "member_id", "type": "nominal", "title": "Member"},
                {"field": "state", "type": "nominal", "title": "State"},
                {"field": "zip", "type": "nominal", "title": "ZIP"},
                {"field": "hcc_score", "type": "quantitative", "title": "HCC Score"},
                {"field": "total_cost", "type": "quantitative", "title": "Claims Cost ($)", "format": "$,.0f"}
            ]
        }
    }
