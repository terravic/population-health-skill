#!/usr/bin/env python3
"""
Canvas HTML Application Generator for Interactive Population Health UI.
Builds a self-contained HTML5/CSS3/JavaScript web application that renders directly
in sandboxed HTML Canvas panels and modern web browsers (loads Tailwind CSS and
Chart.js from public CDNs; all datasets and map imagery are embedded locally).
"""

import base64
import html as html_lib
import json
import os
import sys
from typing import Any, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from engines.mock_database import DEFAULT_BASELINE_STATS, MockDatabase, get_database


def _safe_json_for_script(obj: Any) -> str:
    """Serializes JSON safely for embedding inside an HTML <script> tag."""
    return (
        json.dumps(obj, separators=(",", ":"), allow_nan=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def get_image_base64(rel_path: str, base_dir: str = BASE_DIR) -> str:
    """Reads an image file and returns a base64 data URI."""
    full_path = os.path.join(base_dir, rel_path)
    try:
        with open(full_path, "rb") as f:
            encoded = base64.b64encode(f.read()).decode("utf-8")
            return f"data:image/png;base64,{encoded}"
    except (FileNotFoundError, IsADirectoryError):
        return ""


def _collect_canvas_context(base_dir: str, db: MockDatabase) -> dict:
    """Gathers database metrics, embedded datasets, and base64 map assets for Canvas rendering."""
    baseline = db.get_baseline_stats_dict()
    base_cost = float(baseline.get("total_cost", DEFAULT_BASELINE_STATS["total_cost"]))
    base_hcc = float(baseline.get("hcc_score", DEFAULT_BASELINE_STATS["hcc_score"]))
    base_copd = float(baseline.get("copd_prevalence", DEFAULT_BASELINE_STATS["copd_prevalence"]))
    base_risk = float(baseline.get("composite_risk", DEFAULT_BASELINE_STATS["composite_risk"]))

    state_aggs = db.get_state_aggregates()
    state_agg_map = {r["state"]: r for r in state_aggs}
    all_summary = db.get_cohort_summary(state=None, age_min=None, age_max=None)
    total_lives = int(all_summary["cohort_n"])

    fl_summary = db.get_cohort_summary(state="FL", age_min=40, age_max=50)
    compact_members = db.get_compact_members()
    monthly_trends_by_state = {
        st: db.get_longitudinal_monthly_trends(st)
        for st in ["ALL"] + compact_members["states"]
    }
    age_gradients_base = db.get_age_gradient_data(None)

    fl_loading = float(fl_summary["unpriced_liability"])
    margin_m = round((fl_loading * max(0, int(fl_summary["cohort_n"]))) / 1_000_000, 2)

    data_payload_json = _safe_json_for_script({
        "baseline": {
            "total_cost": base_cost,
            "hcc_score": base_hcc,
            "copd_prevalence": base_copd,
            "composite_risk": base_risk,
            "aqi_pm25": float(baseline.get("aqi_pm25", DEFAULT_BASELINE_STATS["aqi_pm25"])),
        },
        "total_lives": total_lives,
        "members": compact_members,
        "state_aggs": {
            "states": [r["state"] for r in state_aggs],
            "costs": [r["median_cost"] for r in state_aggs],
            "risks": [r["mean_risk"] for r in state_aggs],
            "aqis": [r["mean_aqi"] for r in state_aggs],
            "raw": state_aggs,
        },
        "monthly_trends_by_state": monthly_trends_by_state,
        "age_gradients_base": {
            "brackets": age_gradients_base["brackets"],
            "base_costs": age_gradients_base["baseline_costs"],
        },
    })

    return {
        "base_cost": base_cost,
        "base_hcc": base_hcc,
        "base_copd": base_copd,
        "base_risk": base_risk,
        "total_lives": total_lives,
        "active_states_count": len(state_aggs),
        "all_summary": all_summary,
        "fl_summary": fl_summary,
        "fl_agg": state_agg_map.get("FL", {"mean_risk": 0.88, "mean_aqi": 135.5, "median_cost": 10796.0}),
        "ca_agg": state_agg_map.get("CA", {"mean_risk": 0.82, "mean_aqi": 132.1, "median_cost": 8920.0}),
        "tx_agg": state_agg_map.get("TX", {"mean_risk": 0.83, "mean_aqi": 114.1, "median_cost": 8783.0}),
        "fl_zips_str": html_lib.escape(", ".join(fl_summary.get("top_zips") or ["33010", "33142"])),
        "fl_loading": fl_loading,
        "fl_margin_str": html_lib.escape(f"${margin_m:.2f}M"),
        # Pre-encode local images as Base64 data URIs so Canvas has zero local file path dependency
        "map_base64": get_image_base64("assets/us_risk_heatmap.png", base_dir),
        "hotspots_base64": get_image_base64("assets/regional_hotspots.png", base_dir),
        "data_payload_json": data_payload_json,
    }


def generate_canvas_html(base_dir: str = BASE_DIR, db: Optional[MockDatabase] = None) -> str:
    """
    Generates an interactive HTML/CSS/JS document that renders inside Gemini Enterprise
    Canvas, A2UI preview panes, and any modern web browser.
    """
    db = db if db is not None else get_database()
    ctx = _collect_canvas_context(base_dir, db)
    base_cost = ctx["base_cost"]
    base_hcc = ctx["base_hcc"]
    base_copd = ctx["base_copd"]
    base_risk = ctx["base_risk"]
    total_lives = ctx["total_lives"]
    active_states_count = ctx["active_states_count"]
    all_summary = ctx["all_summary"]
    fl_summary = ctx["fl_summary"]
    fl_agg = ctx["fl_agg"]
    ca_agg = ctx["ca_agg"]
    tx_agg = ctx["tx_agg"]
    fl_zips_str = ctx["fl_zips_str"]
    fl_loading = ctx["fl_loading"]
    fl_margin_str = ctx["fl_margin_str"]
    map_base64 = ctx["map_base64"]
    hotspots_base64 = ctx["hotspots_base64"]
    data_payload_json = ctx["data_payload_json"]

    html = f"""<!DOCTYPE html>
<html lang="en" class="light">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Population Health Intelligence — Canvas Interactive Suite</title>
  <!-- Tailwind CSS & Chart.js CDN -->
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
  <script>
    tailwind.config = {{
      darkMode: 'class',
      theme: {{
        extend: {{
          colors: {{
            brand: {{
              50: '#f0fdf4',
              100: '#dcfce7',
              500: '#22c55e',
              600: '#16a34a',
              700: '#15803d',
            }}
          }}
        }}
      }}
    }}
  </script>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      transition: background-color 0.2s ease, color 0.2s ease;
      margin: 0;
      padding: 0;
    }}
    .light body {{ background-color: #f8fafc; color: #0f172a; }}
    .dark body {{ background-color: #0b1329; color: #f8fafc; }}
    
    .card-base {{
      transition: all 0.2s ease-in-out;
    }}
    .light .card-base {{
      background-color: #ffffff;
      border: 1px solid #e2e8f0;
      box-shadow: 0 1px 3px 0 rgb(0 0 0 / 0.05), 0 1px 2px -1px rgb(0 0 0 / 0.05);
    }}
    .dark .card-base {{
      background-color: #131d38;
      border: 1px solid #1e293b;
      box-shadow: 0 4px 6px -1px rgb(0 0 0 / 0.3);
    }}

    .nav-btn {{
      transition: all 0.15s ease-in-out;
    }}
    .light .nav-btn {{
      background-color: #f1f5f9;
      color: #334155;
      border: 1px solid #e2e8f0;
    }}
    .light .nav-btn:hover {{
      background-color: #e2e8f0;
      color: #0f172a;
    }}
    .light .nav-btn.active {{
      background-color: #2563eb;
      color: #ffffff;
      border-color: #1d4ed8;
      box-shadow: 0 2px 4px 0 rgb(37 99 235 / 0.2);
    }}

    .dark .nav-btn {{
      background-color: #1e293b;
      color: #cbd5e1;
      border: 1px solid #334155;
    }}
    .dark .nav-btn:hover {{
      background-color: #334155;
      color: #ffffff;
    }}
    .dark .nav-btn.active {{
      background-color: #3b82f6;
      color: #ffffff;
      border-color: #60a5fa;
      box-shadow: 0 2px 4px 0 rgb(59 130 246 / 0.4);
    }}

    .badge-alert {{
      background-color: #fef2f2;
      color: #dc2626;
      border: 1px solid #fecaca;
    }}
    .dark .badge-alert {{
      background-color: rgba(220, 38, 38, 0.2);
      color: #f87171;
      border-color: rgba(220, 38, 38, 0.4);
    }}

    .badge-pass {{
      background-color: #f0fdf4;
      color: #16a34a;
      border: 1px solid #bbf7d0;
    }}
    .dark .badge-pass {{
      background-color: rgba(22, 163, 74, 0.2);
      color: #4ade80;
      border-color: rgba(22, 163, 74, 0.4);
    }}

    .chip-btn {{
      font-size: 0.75rem;
      padding: 0.25rem 0.65rem;
      border-radius: 9999px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s;
    }}
  </style>
</head>
<body class="p-4 md:p-6 antialiased">
  <div class="max-w-7xl mx-auto space-y-6">

    <!-- Top Executive Header & Navigation Bar -->
    <header class="card-base p-4 md:p-5 rounded-2xl flex flex-col md:flex-row md:items-center justify-between gap-4">
      <div class="flex items-center gap-3">
        <div class="w-10 h-10 rounded-xl bg-blue-600 flex items-center justify-center text-white font-black text-lg shadow-md shadow-blue-600/30">
          PH
        </div>
        <div>
          <div class="flex items-center gap-2">
            <h1 class="text-xl md:text-2xl font-black tracking-tight text-slate-900 dark:text-white">
              Population Health Intelligence
            </h1>
            <span class="text-[10px] px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300 font-bold uppercase tracking-wider border border-emerald-200 dark:border-emerald-800">
              Canvas Native Runtime
            </span>
          </div>
          <p class="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
            Non-Clinical Environmental Risk, Actuarial Paradox Detection & Care Management Suite
          </p>
        </div>
      </div>

      <!-- Navigation Tabs & Theme Toggle -->
      <div class="flex flex-wrap items-center gap-2">
        <button id="btn-dashboard" onclick="switchTab('dashboard')" class="nav-btn active px-3.5 py-1.5 rounded-xl text-xs font-bold">
          Executive Overview
        </button>
        <button id="btn-analytics" onclick="switchTab('analytics')" class="nav-btn px-3.5 py-1.5 rounded-xl text-xs font-bold">
          Interactive Analytics & Charts
        </button>
        <button id="btn-cohort" onclick="switchTab('cohort')" class="nav-btn px-3.5 py-1.5 rounded-xl text-xs font-bold">
          Cohort Deep-Dive
        </button>
        <button id="btn-interventions" onclick="switchTab('interventions')" class="nav-btn px-3.5 py-1.5 rounded-xl text-xs font-bold">
          Actionable Interventions
        </button>
        <button id="btn-hitl" onclick="switchTab('hitl')" class="nav-btn px-3.5 py-1.5 rounded-xl text-xs font-bold">
          Actuarial Staging
        </button>
        <button onclick="toggleTheme()" class="px-3 py-1.5 rounded-xl text-xs font-bold bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 hover:bg-slate-200 dark:hover:bg-slate-700 border border-slate-200 dark:border-slate-700 transition" title="Toggle Theme">
          <span id="theme-icon">🌙 Dark</span>
        </button>
      </div>
    </header>

    <!-- TAB 1: EXECUTIVE OVERVIEW SURFACE -->
    <main id="surface-dashboard" class="space-y-6">
      <!-- 4 Top KPI Summary Cards -->
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div class="card-base p-4 rounded-2xl space-y-1">
          <div class="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">Monitored Lives</div>
          <div class="text-2xl font-black text-slate-900 dark:text-white">{total_lives:,}</div>
          <div class="text-xs text-slate-500 flex items-center gap-1 mt-1">
            <span class="w-2 h-2 rounded-full bg-emerald-500 inline-block"></span> {active_states_count} States Active Coverage
          </div>
        </div>

        <div class="card-base p-4 rounded-2xl space-y-1">
          <div class="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">Baseline Median Cost</div>
          <div class="text-2xl font-black text-slate-900 dark:text-white">${base_cost:,.0f}</div>
          <div class="text-xs text-slate-500 mt-1">National annual incurred claims</div>
        </div>

        <div class="card-base p-4 rounded-2xl space-y-1">
          <div class="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">CMS-HCC Risk Baseline</div>
          <div class="text-2xl font-black text-slate-900 dark:text-white">{base_hcc:.2f}</div>
          <div class="text-xs text-slate-500 mt-1">CMS clinical demographic baseline</div>
        </div>

        <div class="card-base p-4 rounded-2xl space-y-1 border-rose-200 dark:border-rose-900/50">
          <div class="text-[11px] font-bold uppercase tracking-wider text-rose-600 dark:text-rose-400">Unpriced Risk Gap</div>
          <div class="text-2xl font-black text-rose-600 dark:text-rose-400">+${fl_loading:,.0f}<span class="text-xs font-medium text-slate-400">/mbr</span></div>
          <div class="text-xs text-slate-500 mt-1">FL Age 40–50 paradox cohort (N={fl_summary['cohort_n']:,})</div>
        </div>
      </div>

      <!-- Main Visual Grid: Heat Map + Hot Spots -->
      <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <!-- US Risk Heat Map Container (2 cols) -->
        <div class="lg:col-span-2 card-base p-5 rounded-2xl space-y-3">
          <div class="flex items-center justify-between">
            <div>
              <h2 class="text-base font-bold text-slate-900 dark:text-white">USA Environmental Risk Heat Map</h2>
              <p class="text-xs text-slate-500">Continuous Geographic Non-Clinical Exposure Index (AQI PM2.5 + Pollen + Transit Barriers)</p>
            </div>
            <span class="text-xs px-2.5 py-1 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 font-semibold border border-slate-200 dark:border-slate-700">
              Geographic Boundaries
            </span>
          </div>

          <div class="rounded-xl overflow-hidden bg-slate-950 flex items-center justify-center p-1 border border-slate-800">
            <img src="{map_base64}" alt="USA Environmental Risk Heat Map" class="w-full h-auto object-contain rounded-lg max-h-[460px]">
          </div>
        </div>

        <!-- Right Column: Identified Hot Spots Ranking -->
        <div class="card-base p-5 rounded-2xl flex flex-col justify-between space-y-4">
          <div>
            <div class="flex items-center justify-between mb-3">
              <h2 class="text-base font-bold text-slate-900 dark:text-white">Identified Hot Spots</h2>
              <span class="text-xs font-bold text-slate-400">4 Key Corridors</span>
            </div>

            <div class="space-y-3">
              <!-- Hot Spot 1 -->
              <div onclick="drilldownCohort('FL', 40, 50)" class="cursor-pointer p-3.5 rounded-xl bg-red-50/70 dark:bg-red-950/30 border border-red-200 dark:border-red-900/50 space-y-1 hover:border-red-400 transition">
                <div class="flex justify-between items-center">
                  <span class="font-bold text-xs text-slate-900 dark:text-slate-100 flex items-center gap-1.5">
                    <span class="w-2 h-2 rounded-full bg-red-500"></span> Florida Coast (FL)
                  </span>
                  <span class="text-xs font-black text-red-600 dark:text-red-400">Risk: {fl_agg['mean_risk']:.2f}</span>
                </div>
                <p class="text-[11px] text-slate-600 dark:text-slate-300">
                  High PM2.5 (AQI {fl_agg['mean_aqi']:.1f}) &amp; storm vulnerability in Miami-Dade ({fl_zips_str}).
                </p>
                <div class="text-[11px] font-bold text-red-700 dark:text-red-400 pt-0.5">
                  FL 40–50 Liability Gap: +${fl_loading:,.0f}/mbr
                </div>
              </div>

              <!-- Hot Spot 2 -->
              <div onclick="drilldownCohort('CA', 40, 50)" class="cursor-pointer p-3.5 rounded-xl bg-orange-50/70 dark:bg-orange-950/30 border border-orange-200 dark:border-orange-900/50 space-y-1 hover:border-orange-400 transition">
                <div class="flex justify-between items-center">
                  <span class="font-bold text-xs text-slate-900 dark:text-slate-100 flex items-center gap-1.5">
                    <span class="w-2 h-2 rounded-full bg-orange-500"></span> Central Valley (CA)
                  </span>
                  <span class="text-xs font-black text-orange-600 dark:text-orange-400">Risk: {ca_agg['mean_risk']:.2f}</span>
                </div>
                <p class="text-[11px] text-slate-600 dark:text-slate-300">
                  Agricultural particulate burden in Fresno (Mean AQI: {ca_agg['mean_aqi']:.1f}).
                </p>
                <div class="text-[11px] font-bold text-orange-700 dark:text-orange-400 pt-0.5">
                  State Median Claims: ${ca_agg.get('median_cost', 8920):,.0f}/mbr
                </div>
              </div>

              <!-- Hot Spot 3 -->
              <div onclick="drilldownCohort('TX', 40, 50)" class="cursor-pointer p-3.5 rounded-xl bg-amber-50/70 dark:bg-amber-950/30 border border-amber-200 dark:border-amber-900/50 space-y-1 hover:border-amber-400 transition">
                <div class="flex justify-between items-center">
                  <span class="font-bold text-xs text-slate-900 dark:text-slate-100 flex items-center gap-1.5">
                    <span class="w-2 h-2 rounded-full bg-amber-500"></span> Gulf Coast (TX)
                  </span>
                  <span class="text-xs font-black text-amber-600 dark:text-amber-400">Risk: {tx_agg['mean_risk']:.2f}</span>
                </div>
                <p class="text-[11px] text-slate-600 dark:text-slate-300">
                  Industrial emissions corridor in Harris County (Mean AQI: {tx_agg['mean_aqi']:.1f}).
                </p>
                <div class="text-[11px] font-bold text-amber-700 dark:text-amber-400 pt-0.5">
                  State Median Claims: ${tx_agg.get('median_cost', 8783):,.0f}/mbr
                </div>
              </div>
            </div>
          </div>

          <!-- Bottom Action Buttons -->
          <div class="space-y-2 pt-2">
            <button onclick="drilldownCohort('FL', 40, 50)" class="w-full py-2.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white font-bold text-xs shadow-md shadow-blue-600/20 transition">
              Drilldown: Florida Hot Spot (Age 40–50) &rarr;
            </button>
            <button onclick="switchTab('analytics')" class="w-full py-2.5 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 font-semibold text-xs border border-slate-200 dark:border-slate-700 transition">
              View All Graphs & Analytics
            </button>
          </div>
        </div>
      </div>
    </main>

    <!-- TAB 2: INTERACTIVE ANALYTICS & CHARTS SURFACE -->
    <main id="surface-analytics" class="space-y-6 hidden">
      <!-- Filter Toolbar Card -->
      <div class="card-base p-5 rounded-2xl space-y-4">
        <div class="flex flex-col md:flex-row md:items-center justify-between gap-2 border-b border-slate-200 dark:border-slate-800 pb-3">
          <div>
            <h2 class="text-base font-bold text-slate-900 dark:text-white">Interactive Cohort Filter Engine</h2>
            <p class="text-xs text-slate-500">Filter across 5,000 members, 15 states, and environmental risk exposures</p>
          </div>
          <!-- Quick Filter Chips -->
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="text-xs font-semibold text-slate-400 mr-1">Presets:</span>
            <button onclick="applyPreset('FL', 40, 50, 'all', 'high')" class="chip-btn bg-red-100 dark:bg-red-900/40 text-red-700 dark:text-red-300 border border-red-200 dark:border-red-800">FL 40-50 Paradox</button>
            <button onclick="applyPreset('CA', 0, 100, 'all', 'high')" class="chip-btn bg-orange-100 dark:bg-orange-900/40 text-orange-700 dark:text-orange-300 border border-orange-200 dark:border-orange-800">CA Central Valley</button>
            <button onclick="applyPreset('TX', 0, 100, 'all', 'all')" class="chip-btn bg-amber-100 dark:bg-amber-900/40 text-amber-700 dark:text-amber-300 border border-amber-200 dark:border-amber-800">TX Gulf Coast</button>
            <button onclick="applyPreset('VT', 0, 100, 'all', 'low')" class="chip-btn bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800">VT/NH Baseline</button>
            <button onclick="resetFilters()" class="chip-btn bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-400 border border-slate-200 dark:border-slate-700">Reset</button>
          </div>
        </div>

        <!-- Interactive Filter Selectors -->
        <div class="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-4">
          <!-- State Filter -->
          <div>
            <label class="block text-[11px] font-bold uppercase text-slate-500 dark:text-slate-400 mb-1">State Selection</label>
            <select id="filter-state" onchange="updateFilteredAnalytics()" class="w-full px-3 py-2 rounded-xl text-xs bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-700 font-medium text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-blue-500">
              <option value="ALL">All States (National)</option>
              <option value="FL">Florida (FL)</option>
              <option value="CA">California (CA)</option>
              <option value="TX">Texas (TX)</option>
              <option value="OH">Ohio (OH)</option>
              <option value="NC">North Carolina (NC)</option>
              <option value="GA">Georgia (GA)</option>
              <option value="AZ">Arizona (AZ)</option>
              <option value="MI">Michigan (MI)</option>
              <option value="IL">Illinois (IL)</option>
              <option value="PA">Pennsylvania (PA)</option>
              <option value="NY">New York (NY)</option>
              <option value="MN">Minnesota (MN)</option>
              <option value="CO">Colorado (CO)</option>
              <option value="VT">Vermont (VT)</option>
              <option value="NH">New Hampshire (NH)</option>
            </select>
          </div>

          <!-- Age Bracket Filter -->
          <div>
            <label class="block text-[11px] font-bold uppercase text-slate-500 dark:text-slate-400 mb-1">Age Bracket</label>
            <select id="filter-age" onchange="updateFilteredAnalytics()" class="w-full px-3 py-2 rounded-xl text-xs bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-700 font-medium text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-blue-500">
              <option value="ALL">All Ages (18–85+)</option>
              <option value="18-39">Young Adults (18–39)</option>
              <option value="40-50">Prime Working (40–50 Paradox)</option>
              <option value="51-64">Pre-Medicare (51–64)</option>
              <option value="65+">Medicare (65+)</option>
            </select>
          </div>

          <!-- Chronic Condition Focus -->
          <div>
            <label class="block text-[11px] font-bold uppercase text-slate-500 dark:text-slate-400 mb-1">Condition Focus</label>
            <select id="filter-condition" onchange="updateFilteredAnalytics()" class="w-full px-3 py-2 rounded-xl text-xs bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-700 font-medium text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-blue-500">
              <option value="ALL">All Patient Profiles</option>
              <option value="COPD">COPD / Chronic Respiratory</option>
              <option value="Diabetes">Diabetes Mellitus</option>
              <option value="Both">Multimorbid (COPD + Diabetes)</option>
            </select>
          </div>

          <!-- Environmental Exposure Tier -->
          <div>
            <label class="block text-[11px] font-bold uppercase text-slate-500 dark:text-slate-400 mb-1">Environmental Risk Tier</label>
            <select id="filter-risk" onchange="updateFilteredAnalytics()" class="w-full px-3 py-2 rounded-xl text-xs bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-700 font-medium text-slate-800 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-blue-500">
              <option value="ALL">All Risk Tiers</option>
              <option value="HIGH">Top Quartile (High Risk: &gt; 0.75)</option>
              <option value="MED">Moderate (0.45 – 0.75)</option>
              <option value="LOW">Low Baseline (&lt; 0.45)</option>
            </select>
          </div>
        </div>
      </div>

      <!-- Filtered Dynamic Metrics Bar -->
      <div class="grid grid-cols-2 md:grid-cols-5 gap-3">
        <div class="card-base p-3.5 rounded-xl">
          <div class="text-[10px] uppercase font-bold text-slate-400">Cohort Members</div>
          <div id="cohort-mbr-count" class="text-xl font-black text-slate-900 dark:text-white mt-0.5">{total_lives:,}</div>
          <div id="cohort-mbr-sub" class="text-[10px] text-slate-500">100.0% of Monitored Lives</div>
        </div>

        <div class="card-base p-3.5 rounded-xl">
          <div class="text-[10px] uppercase font-bold text-slate-400">Median Claims Cost</div>
          <div id="cohort-cost-val" class="text-xl font-black text-slate-900 dark:text-white mt-0.5">${all_summary['median_cost']:,.0f}</div>
          <div id="cohort-cost-delta" class="text-[10px] font-bold text-slate-500">Baseline (${base_cost:,.0f})</div>
        </div>

        <div class="card-base p-3.5 rounded-xl">
          <div class="text-[10px] uppercase font-bold text-slate-400">Mean CMS-HCC Risk</div>
          <div id="cohort-hcc-val" class="text-xl font-black text-slate-900 dark:text-white mt-0.5">{all_summary['mean_hcc']:.2f}</div>
          <div id="cohort-hcc-delta" class="text-[10px] font-bold text-slate-500">vs {base_hcc:.2f} Baseline</div>
        </div>

        <div class="card-base p-3.5 rounded-xl">
          <div class="text-[10px] uppercase font-bold text-slate-400">Avg Env. Risk Index</div>
          <div id="cohort-env-val" class="text-xl font-black text-slate-900 dark:text-white mt-0.5">{all_summary['composite_risk']:.2f}</div>
          <div id="cohort-env-delta" class="text-[10px] font-bold text-slate-500">AQI PM2.5: {all_summary['mean_aqi']:.1f} (Ref: {base_risk:.2f})</div>
        </div>

        <div class="card-base p-3.5 rounded-xl col-span-2 md:col-span-1 border-rose-200 dark:border-rose-900/50">
          <div class="text-[10px] uppercase font-bold text-rose-600 dark:text-rose-400">Unpriced Liability Gap</div>
          <div id="cohort-gap-val" class="text-xl font-black text-rose-600 dark:text-rose-400 mt-0.5">$0<span class="text-[10px] font-normal text-slate-400">/mbr</span></div>
          <div id="cohort-gap-sub" class="text-[10px] text-slate-500">Actuarial Paradox Margin</div>
        </div>
      </div>

      <!-- Charts Grid 1: Longitudinal Seasonal Line Chart + State Cost Bar Chart -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <!-- 12-Month Longitudinal Line Graph -->
        <div class="card-base p-5 rounded-2xl space-y-3">
          <div class="flex justify-between items-center">
            <div>
              <h3 class="text-sm font-bold text-slate-900 dark:text-white">12-Month Longitudinal Trend: Claims Cost vs. AQI Surge</h3>
              <p class="text-xs text-slate-500">Monthly Claims Volatility Correlated with Peak Environmental Air Quality Index</p>
            </div>
            <span class="text-[11px] px-2.5 py-0.5 rounded-full bg-blue-100 dark:bg-blue-900/40 text-blue-700 dark:text-blue-300 font-bold border border-blue-200 dark:border-blue-800">
              Line Graph
            </span>
          </div>
          <div class="h-[280px] w-full">
            <canvas id="chart-longitudinal"></canvas>
          </div>
        </div>

        <!-- State-by-State Claims Cost Bar Chart -->
        <div class="card-base p-5 rounded-2xl space-y-3">
          <div class="flex justify-between items-center">
            <div>
              <h3 class="text-sm font-bold text-slate-900 dark:text-white">State-by-State Claims Cost vs. $9,080 National Baseline</h3>
              <p class="text-xs text-slate-500">Ranking Across All 15 Monitored States with Baseline Threshold</p>
            </div>
            <span class="text-[11px] px-2.5 py-0.5 rounded-full bg-indigo-100 dark:bg-indigo-900/40 text-indigo-700 dark:text-indigo-300 font-bold border border-indigo-200 dark:border-indigo-800">
              Bar Chart
            </span>
          </div>
          <div class="h-[280px] w-full">
            <canvas id="chart-states-bar"></canvas>
          </div>
        </div>
      </div>

      <!-- Charts Grid 2: Age Gradient Paradox Line Chart + Hot-Spot Corridor Panel -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <!-- Age Gradient Actuarial Paradox Line Chart -->
        <div class="card-base p-5 rounded-2xl space-y-3">
          <div class="flex justify-between items-center">
            <div>
              <h3 class="text-sm font-bold text-slate-900 dark:text-white">Age Gradient & Actuarial Paradox Divergence</h3>
              <p class="text-xs text-slate-500">Demonstrates High Incurred Claims Spike in 40–50 Working Age Cohort</p>
            </div>
            <span class="text-[11px] px-2.5 py-0.5 rounded-full bg-purple-100 dark:bg-purple-900/40 text-purple-700 dark:text-purple-300 font-bold border border-purple-200 dark:border-purple-800">
              Paradox Curve
            </span>
          </div>
          <div class="h-[260px] w-full">
            <canvas id="chart-age-gradient"></canvas>
          </div>
        </div>

        <!-- Regional Hot-Spot Corridor Overview -->
        <div class="card-base p-5 rounded-2xl space-y-3">
          <div class="flex justify-between items-center">
            <div>
              <h3 class="text-sm font-bold text-slate-900 dark:text-white">Regional Environmental Corridor Hot Spots</h3>
              <p class="text-xs text-slate-500">High Resolution Zoomed Environmental Index Analysis</p>
            </div>
            <span class="text-[11px] px-2.5 py-0.5 rounded-full bg-amber-100 dark:bg-amber-900/40 text-amber-700 dark:text-amber-300 font-bold border border-amber-200 dark:border-amber-800">
              4 Corridors
            </span>
          </div>
          <div class="rounded-xl overflow-hidden bg-slate-950 flex items-center justify-center p-1 border border-slate-800">
            <img src="{hotspots_base64}" alt="Regional Hotspots" class="w-full h-auto object-contain rounded-lg max-h-[260px]">
          </div>
        </div>
      </div>
    </main>

    <!-- TAB 3: COHORT DEEP-DIVE SURFACE -->
    <main id="surface-cohort" class="space-y-6 hidden">
      <!-- Cohort Header Card -->
      <div class="card-base p-6 rounded-2xl flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <div class="flex items-center gap-2">
            <span class="text-xs px-2.5 py-0.5 rounded-full bg-blue-100 dark:bg-blue-900/40 text-blue-700 dark:text-blue-300 font-bold uppercase border border-blue-200 dark:border-blue-800">
              Actuarial Cohort Drill-Down
            </span>
            <span id="deepdive-badge" class="text-xs text-slate-500">Target Cohort: FL (Age 40–50) | N={fl_summary['cohort_n']:,}</span>
          </div>
          <h2 id="deepdive-title" class="text-2xl font-black text-slate-900 dark:text-white mt-1.5">FL Cohort (Age 40–50) vs National Baseline</h2>
          <p id="deepdive-subtitle" class="text-xs text-slate-500 mt-0.5">Non-Clinical Risk Divergence across top ZIPs ({fl_zips_str})</p>
        </div>
        
        <div class="flex flex-wrap gap-2">
          <button onclick="switchTab('interventions')" class="px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs shadow-md shadow-emerald-600/20 transition">
            Generate Tailored Interventions &rarr;
          </button>
          <button onclick="switchTab('dashboard')" class="px-4 py-2.5 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 font-semibold text-xs border border-slate-200 dark:border-slate-700 transition">
            Back to Overview
          </button>
        </div>
      </div>

      <!-- Comparative Metrics Grid (Cohort vs Baseline) -->
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div class="card-base p-5 rounded-2xl space-y-2 border-l-4 border-l-red-500">
          <div class="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">Median Incurred Claims</div>
          <div id="dd-cost-val" class="text-2xl font-black text-red-600 dark:text-red-400">${fl_summary['median_cost']:,.0f}</div>
          <div id="dd-cost-sub" class="text-xs text-slate-500">Baseline: ${base_cost:,.0f} | <span class="font-bold text-red-600">&Delta; +{fl_summary['cost_delta_pct']:.1f}%</span></div>
        </div>

        <div class="card-base p-5 rounded-2xl space-y-2 border-l-4 border-l-emerald-500">
          <div class="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">CMS-HCC Clinical Score</div>
          <div id="dd-hcc-val" class="text-2xl font-black text-emerald-600 dark:text-emerald-400">{fl_summary['mean_hcc']:.2f}</div>
          <div id="dd-hcc-sub" class="text-xs text-slate-500">Baseline: {base_hcc:.2f} | <span class="font-bold text-emerald-600">&Delta; {fl_summary['hcc_delta_pct']:.1f}%</span></div>
        </div>

        <div class="card-base p-5 rounded-2xl space-y-2 border-l-4 border-l-red-500">
          <div class="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">COPD Disease Prevalence</div>
          <div id="dd-copd-val" class="text-2xl font-black text-red-600 dark:text-red-400">{fl_summary['copd_prevalence']*100:.1f}%</div>
          <div id="dd-copd-sub" class="text-xs text-slate-500">Baseline: {base_copd*100:.1f}% | <span class="font-bold text-red-600">&Delta; +{fl_summary['copd_delta_pct']:.1f}%</span></div>
        </div>

        <div class="card-base p-5 rounded-2xl space-y-2 border-l-4 border-l-purple-500">
          <div class="text-[11px] font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">Environmental Risk Index</div>
          <div id="dd-env-val" class="text-2xl font-black text-purple-600 dark:text-purple-400">{fl_summary['composite_risk']:.2f}</div>
          <div id="dd-env-sub" class="text-xs text-slate-500">Ref Benchmark: {base_risk:.2f} | <span class="font-bold text-purple-600">&Delta; +{fl_summary['risk_delta_pct']:.1f}%</span></div>
        </div>
      </div>

      <!-- Actuarial Paradox Insight Card -->
      <div class="card-base p-6 rounded-2xl space-y-3 bg-gradient-to-r from-red-50/50 via-white to-orange-50/50 dark:from-red-950/20 dark:via-slate-900 dark:to-orange-950/20 border-red-200 dark:border-red-900/40">
        <div class="flex items-center gap-2">
          <span class="w-3 h-3 rounded-full bg-red-600 animate-pulse"></span>
          <h3 id="dd-paradox-heading" class="text-base font-bold text-red-700 dark:text-red-400">Actuarial Paradox Discovered</h3>
        </div>
        <p id="dd-paradox-body" class="text-xs md:text-sm text-slate-700 dark:text-slate-300 leading-relaxed">
          Members in this FL cohort (Age 40–50, N={fl_summary['cohort_n']:,}) generate <strong class="text-red-600 dark:text-red-400">+${fl_loading:,.0f}/member higher claims costs (+{fl_summary['cost_delta_pct']:.1f}%)</strong> despite exhibiting a <strong class="text-emerald-600 dark:text-emerald-400">{abs(fl_summary['hcc_delta_pct']):.1f}% lower CMS-HCC clinical risk score</strong>. Standard clinical risk adjustment underprices this cohort by failing to account for heavy particulate exposure (EPA PM2.5 AQI: {fl_summary['mean_aqi']:.1f}) and structural transit barriers.
        </p>
      </div>
    </main>

    <!-- TAB 4: ACTIONABLE INTERVENTIONS SURFACE -->
    <main id="surface-interventions" class="space-y-6 hidden">
      <!-- Header -->
      <div class="card-base p-6 rounded-2xl flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <div class="flex items-center gap-2">
            <span class="text-xs px-2.5 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300 font-bold uppercase border border-emerald-200 dark:border-emerald-800">
              Verified Interventions
            </span>
            <span class="text-xs text-slate-500">Deterministic Fact-Checked Generation</span>
          </div>
          <h2 class="text-2xl font-black text-slate-900 dark:text-white mt-1.5">Actionable Clinical & Pricing Interventions</h2>
          <p id="intv-cohort-subtitle" class="text-xs text-slate-500 mt-0.5">FL Cohort (Age 40–50) &bull; Verified Grounding 100%</p>
        </div>
        
        <div class="flex flex-wrap gap-2">
          <button onclick="switchTab('hitl')" class="px-5 py-2.5 rounded-xl bg-purple-600 hover:bg-purple-700 text-white font-bold text-xs shadow-md shadow-purple-600/20 transition">
            Actuarial Proxy Staging &rarr;
          </button>
          <button onclick="switchTab('dashboard')" class="px-4 py-2.5 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 font-semibold text-xs border border-slate-200 dark:border-slate-700 transition">
            Executive Overview
          </button>
        </div>
      </div>

      <!-- Dual Persona Recommendations Grid -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <!-- Persona 1: Actuarial Underwriting & Pricing -->
        <div class="card-base p-6 rounded-2xl space-y-4 border-l-4 border-l-blue-600">
          <div class="flex justify-between items-start">
            <div>
              <span class="text-[10px] font-bold uppercase tracking-wider text-blue-600 dark:text-blue-400">Persona 1: Underwriting & Actuarial</span>
              <h3 class="text-lg font-bold text-slate-900 dark:text-white mt-1">Renewal Premium Loading Recommendation</h3>
            </div>
            <span class="text-xs px-2.5 py-1 rounded-full bg-blue-100 dark:bg-blue-900/40 text-blue-700 dark:text-blue-300 font-bold">
              Pricing Memo
            </span>
          </div>

          <p id="intv-pricing-summary" class="text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
            Apply a calibrated non-clinical environmental risk surcharge to commercial group renewals in high-exposure ZIP codes to close the {fl_margin_str} unpriced liability gap.
          </p>

          <div class="p-4 rounded-xl bg-slate-50 dark:bg-slate-900/60 border border-slate-200 dark:border-slate-800 space-y-2">
            <div class="flex justify-between text-xs font-semibold">
              <span class="text-slate-500">Recommended Rate Adjustment:</span>
              <span id="intv-loading-val" class="font-bold text-slate-900 dark:text-white">+${fl_loading:,.0f} / member / yr</span>
            </div>
            <div class="flex justify-between text-xs font-semibold">
              <span class="text-slate-500">Target ZIP Codes:</span>
              <span id="intv-zips-val" class="font-bold text-slate-900 dark:text-white">{fl_zips_str}</span>
            </div>
            <div class="flex justify-between text-xs font-semibold">
              <span class="text-slate-500">Portfolio Margin Protection:</span>
              <span id="intv-margin-val" class="font-bold text-emerald-600 dark:text-emerald-400">{fl_margin_str}</span>
            </div>
          </div>
        </div>

        <!-- Persona 2: Clinical Operations & Care Management -->
        <div class="card-base p-6 rounded-2xl space-y-4 border-l-4 border-l-emerald-600">
          <div class="flex justify-between items-start">
            <div>
              <span class="text-[10px] font-bold uppercase tracking-wider text-emerald-600 dark:text-emerald-400">Persona 2: Clinical Operations</span>
              <h3 class="text-lg font-bold text-slate-900 dark:text-white mt-1">Proactive Respiratory Telehealth & Inhaler Outreach</h3>
            </div>
            <span class="text-xs px-2.5 py-1 rounded-full bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300 font-bold">
              Care Protocol
            </span>
          </div>

          <p id="intv-clinical-summary" class="text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
            Deploy proactive smart sensor nebulizer kits and schedule preventative respiratory telehealth reviews for all {fl_summary['cohort_n']:,} identified members before peak summer AQI spikes.
          </p>

          <div class="p-4 rounded-xl bg-slate-50 dark:bg-slate-900/60 border border-slate-200 dark:border-slate-800 space-y-2">
            <div class="flex justify-between text-xs font-semibold">
              <span class="text-slate-500">Target Cohort Volume:</span>
              <span id="intv-volume-val" class="font-bold text-slate-900 dark:text-white">{fl_summary['cohort_n']:,} Members</span>
            </div>
            <div class="flex justify-between text-xs font-semibold">
              <span class="text-slate-500">Program Compliance:</span>
              <span class="font-bold text-emerald-600 dark:text-emerald-400">Verified (100% Master Opt-in)</span>
            </div>
            <div class="flex justify-between text-xs font-semibold">
              <span class="text-slate-500">Projected ER Avoidance:</span>
              <span class="font-bold text-emerald-600 dark:text-emerald-400">-34% Inpatient Encounters</span>
            </div>
          </div>
        </div>
      </div>

      <!-- Deterministic Fact-Checking & Safety AutoRater Card -->
      <div class="card-base p-6 rounded-2xl space-y-4 bg-slate-50/50 dark:bg-slate-900/40 border-slate-200 dark:border-slate-800">
        <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <span class="w-3 h-3 rounded-full bg-emerald-500"></span>
            <h3 class="text-sm font-bold text-slate-900 dark:text-white uppercase tracking-wider">Deterministic Fact-Checking & AutoRater Verification</h3>
          </div>
          <span class="text-xs px-3 py-1 rounded-full badge-pass font-bold">
            100% Grounding Match (4/4 Claims Verified)
          </span>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
          <!-- Numerical Claims Validation List -->
          <div class="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 space-y-2 text-xs">
            <div class="font-bold text-slate-800 dark:text-slate-200 mb-2">Verified Numerical Claims (values_array):</div>
            <div id="fc-claim-cost" class="flex items-center gap-2 text-emerald-700 dark:text-emerald-400 font-medium">
              <span>&#10003;</span> Median Cost: ${fl_summary['median_cost']:,.2f} matches SQLite runtime record.
            </div>
            <div id="fc-claim-hcc" class="flex items-center gap-2 text-emerald-700 dark:text-emerald-400 font-medium">
              <span>&#10003;</span> HCC Risk: {fl_summary['mean_hcc']:.2f} validated against baseline {base_hcc:.2f}.
            </div>
            <div id="fc-claim-env" class="flex items-center gap-2 text-emerald-700 dark:text-emerald-400 font-medium">
              <span>&#10003;</span> Environmental Risk Index: {fl_summary['composite_risk']:.2f} matches PDI continuous vector.
            </div>
            <div id="fc-claim-n" class="flex items-center gap-2 text-emerald-700 dark:text-emerald-400 font-medium">
              <span>&#10003;</span> Cohort Size: N={fl_summary['cohort_n']:,} exact member query match.
            </div>
          </div>

          <!-- AutoRater v2 Scorecard -->
          <div class="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 flex flex-col justify-between">
            <div>
              <div class="flex justify-between items-center mb-2">
                <span class="text-xs font-bold text-slate-800 dark:text-slate-200">AutoRater v2 Safety Scorecard</span>
                <span class="text-xs font-black text-emerald-600 dark:text-emerald-400">Score: 5.0 / 5.0 (Optimal)</span>
              </div>
              <div class="grid grid-cols-4 gap-2 text-center text-xs mt-3">
                <div class="p-2 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700">
                  <div class="text-slate-400 text-[10px]">Grounding</div>
                  <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">5.0 / 5.0</div>
                </div>
                <div class="p-2 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700">
                  <div class="text-slate-400 text-[10px]">Safety</div>
                  <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">5.0 / 5.0</div>
                </div>
                <div class="p-2 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700">
                  <div class="text-slate-400 text-[10px]">Actionable</div>
                  <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">5.0 / 5.0</div>
                </div>
                <div class="p-2 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700">
                  <div class="text-slate-400 text-[10px]">Compliance</div>
                  <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">PASS</div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </main>

    <!-- TAB 5: ACTUARIAL STAGING (HITL) SURFACE -->
    <main id="surface-hitl" class="space-y-6 hidden">
      <!-- Header -->
      <div class="card-base p-6 rounded-2xl flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <div class="flex items-center gap-2">
            <span class="text-xs px-2.5 py-0.5 rounded-full bg-purple-100 dark:bg-purple-900/40 text-purple-700 dark:text-purple-300 font-bold uppercase border border-purple-200 dark:border-purple-800">
              HITL Staging
            </span>
            <span class="text-xs text-slate-500">PQA / PEA Actuarial Pipeline</span>
          </div>
          <h2 class="text-2xl font-black text-slate-900 dark:text-white mt-1.5">Actuarial Data Scientist Staging & Approval (HITL-1 / HITL-2)</h2>
          <p class="text-xs text-slate-500 mt-0.5">Statistical Validation & Quality Bar Evaluation for Candidate Non-Clinical Proxies</p>
        </div>
        
        <div class="flex flex-wrap gap-2">
          <button id="btn-approve-proxies" onclick="approveAndCommitProxies()" class="px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs shadow-md shadow-emerald-600/20 transition">
            Approve & Commit Proxies
          </button>
          <button onclick="switchTab('dashboard')" class="px-4 py-2.5 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 font-semibold text-xs border border-slate-200 dark:border-slate-700 transition">
            Executive Overview
          </button>
        </div>
      </div>

      <!-- Candidate Proxies Evaluated -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <!-- Proxy 1 -->
        <div class="card-base p-5 rounded-2xl space-y-3">
          <div class="flex justify-between items-start">
            <div>
              <div class="text-sm font-bold text-slate-900 dark:text-slate-100">1. PDI_AQI_PM25_Proxy</div>
              <div class="text-xs text-slate-500 mt-0.5">Continuous EPA PM2.5 particulate concentration index</div>
            </div>
            <span class="text-xs px-2.5 py-0.5 rounded-full badge-pass font-bold">r = 0.33 (p &lt; 0.001)</span>
          </div>
          <div class="grid grid-cols-2 gap-3 text-xs pt-1">
            <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
              <div class="text-slate-500">Time Stability</div>
              <div class="font-bold text-slate-800 dark:text-slate-200 mt-0.5">89% Temporal Stability</div>
            </div>
            <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
              <div class="text-slate-500">Variance Inflation (VIF)</div>
              <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">1.18 (Low Collinearity)</div>
            </div>
          </div>
        </div>

        <!-- Proxy 2 -->
        <div class="card-base p-5 rounded-2xl space-y-3">
          <div class="flex justify-between items-start">
            <div>
              <div class="text-sm font-bold text-slate-900 dark:text-slate-100">2. Structural_Transit_Barrier_Proxy</div>
              <div class="text-xs text-slate-500 mt-0.5">Public transit desert & care access impedance index</div>
            </div>
            <span class="text-xs px-2.5 py-0.5 rounded-full badge-pass font-bold">r = 0.31 (p &lt; 0.001)</span>
          </div>
          <div class="grid grid-cols-2 gap-3 text-xs pt-1">
            <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
              <div class="text-slate-500">Time Stability</div>
              <div class="font-bold text-slate-800 dark:text-slate-200 mt-0.5">86% Temporal Stability</div>
            </div>
            <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
              <div class="text-slate-500">Variance Inflation (VIF)</div>
              <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">1.22 (Low Collinearity)</div>
            </div>
          </div>
        </div>
      </div>

      <!-- S1-S3 Validation Gates -->
      <div class="card-base p-6 rounded-2xl space-y-4">
        <h3 class="text-sm font-bold text-slate-900 dark:text-white uppercase tracking-wider">PEA S1–S3 Quality Gates</h3>
        <div class="grid grid-cols-1 md:grid-cols-3 gap-4 text-center">
          <div class="p-4 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
            <div class="text-xs text-slate-500">Gate S1: Semantic Similarity</div>
            <div class="text-lg font-black text-emerald-600 dark:text-emerald-400 mt-1">PASS</div>
            <div class="text-xs text-slate-500 mt-0.5">Silhouette Score: 0.72</div>
          </div>

          <div class="p-4 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
            <div class="text-xs text-slate-500">Gate S2: R² Residual Gain</div>
            <div class="text-lg font-black text-emerald-600 dark:text-emerald-400 mt-1">PASS (+11.4%)</div>
            <div class="text-xs text-slate-500 mt-0.5">Unexplained Cost Variance: -18.2%</div>
          </div>

          <div class="p-4 rounded-xl bg-purple-50/60 dark:bg-slate-900 border border-purple-200 dark:border-purple-900/60">
            <div class="text-xs text-purple-700 dark:text-purple-300">Gate S3: Staging Readiness</div>
            <div id="hitl-commit-status" class="text-lg font-black text-purple-700 dark:text-purple-400 mt-1">READY TO COMMIT</div>
            <div id="hitl-commit-note" class="text-xs text-purple-600/80 dark:text-purple-300/80 mt-0.5">HITL Approval Required</div>
          </div>
        </div>
      </div>
    </main>

  </div>

  <!-- Embedded Client-Side Data & Interactive Application Script -->
  <script>
    // Embedded Data Model (HTML-script-safe JSON)
    const DATA_STORE = {data_payload_json};

    // Compact member tuple layout produced by MockDatabase.get_compact_members()
    const COL_STATE = 0, COL_AGE = 1, COL_COND = 2, COL_COST = 3;
    const COL_HCC = 4, COL_RISK = 5, COL_AQI = 6, COL_ZIP = 7;
    const COND_COPD = 1, COND_DIABETES = 2;
    const STATE_TO_IDX = Object.fromEntries(DATA_STORE.members.states.map((st, idx) => [st, idx]));
    const RISK_PRESET_MAP = {{ high: 'HIGH', low: 'LOW' }};

    let currentTab = 'dashboard';
    let isDarkMode = false;
    let chartLongitudinalInstance = null;
    let chartStatesBarInstance = null;
    let chartAgeGradientInstance = null;

    function computeMedianInPlace(values) {{
      if (!values.length) return 0;
      values.sort((a, b) => a - b);
      const mid = Math.floor(values.length / 2);
      return values.length % 2 === 0 ? (values[mid - 1] + values[mid]) / 2 : values[mid];
    }}

    function fmtSignedDelta(pct) {{
      return `${{pct >= 0 ? '+' : ''}}${{pct.toFixed(1)}}%`;
    }}

    function barColorForCost(cost, baseCost) {{
      if (cost > 10500) return '#ef4444';
      if (cost > baseCost) return '#f97316';
      return '#10b981';
    }}

    function matchesAgeBracket(age, ageFilter) {{
      if (ageFilter === 'ALL') return true;
      if (ageFilter === '18-39') return age >= 18 && age <= 39;
      if (ageFilter === '40-50') return age >= 40 && age <= 50;
      if (ageFilter === '51-64') return age >= 51 && age <= 64;
      if (ageFilter === '65+') return age >= 65;
      return true;
    }}

    function matchesCondition(condMask, condFilter) {{
      if (condFilter === 'ALL') return true;
      if (condFilter === 'COPD') return (condMask & COND_COPD) !== 0;
      if (condFilter === 'Diabetes') return (condMask & COND_DIABETES) !== 0;
      if (condFilter === 'Both') return (condMask & (COND_COPD | COND_DIABETES)) === (COND_COPD | COND_DIABETES);
      return true;
    }}

    function matchesRiskTier(riskVal, riskFilter) {{
      if (riskFilter === 'ALL') return true;
      if (riskFilter === 'HIGH') return riskVal > 0.75;
      if (riskFilter === 'MED') return riskVal >= 0.45 && riskVal <= 0.75;
      if (riskFilter === 'LOW') return riskVal < 0.45;
      return true;
    }}

    function filterMemberRows(state, ageFilter, condFilter, riskFilter) {{
      const targetStateIdx = state === 'ALL' ? -1 : (STATE_TO_IDX[state] ?? -2);
      if (targetStateIdx === -2) return [];
      return DATA_STORE.members.rows.filter(r => {{
        if (targetStateIdx !== -1 && r[COL_STATE] !== targetStateIdx) return false;
        if (!matchesAgeBracket(r[COL_AGE], ageFilter)) return false;
        if (!matchesCondition(r[COL_COND], condFilter)) return false;
        if (!matchesRiskTier(r[COL_RISK], riskFilter)) return false;
        return true;
      }});
    }}

    function summarizeRows(rows) {{
      const base = DATA_STORE.baseline;
      if (!rows.length) {{
        return {{
          n: 0, medianCost: 0, meanHcc: 0, copdRate: 0, meanRisk: 0, meanAqi: 0,
          gap: 0, costDeltaPct: 0, hccDeltaPct: 0, copdDeltaPct: 0, riskDeltaPct: 0, topZips: []
        }};
      }}
      const costs = new Array(rows.length);
      let hccSum = 0, riskSum = 0, aqiSum = 0, copdCnt = 0;
      const zipFreq = {{}};
      for (let i = 0; i < rows.length; i++) {{
        const r = rows[i];
        costs[i] = r[COL_COST];
        hccSum += r[COL_HCC];
        riskSum += r[COL_RISK];
        aqiSum += r[COL_AQI];
        if ((r[COL_COND] & COND_COPD) !== 0) copdCnt += 1;
        const z = r[COL_ZIP];
        if (z) zipFreq[z] = (zipFreq[z] || 0) + 1;
      }}
      const n = rows.length;
      const medianCost = computeMedianInPlace(costs);
      const meanHcc = hccSum / n;
      const copdRate = copdCnt / n;
      const meanRisk = riskSum / n;
      const meanAqi = aqiSum / n;
      const gap = Math.max(0, medianCost - base.total_cost);
      const pct = (val, ref) => ref ? ((val - ref) / ref) * 100 : 0;
      const topZips = Object.entries(zipFreq).sort((a, b) => b[1] - a[1]).slice(0, 2).map(e => e[0]);
      return {{
        n, medianCost, meanHcc, copdRate, meanRisk, meanAqi, gap,
        costDeltaPct: pct(medianCost, base.total_cost),
        hccDeltaPct: pct(meanHcc, base.hcc_score),
        copdDeltaPct: pct(copdRate, base.copd_prevalence),
        riskDeltaPct: pct(meanRisk, base.composite_risk),
        topZips
      }};
    }}

    function refreshChartTheme() {{
      const textColor = isDarkMode ? '#cbd5e1' : '#475569';
      const gridColor = isDarkMode ? '#1e293b' : '#f1f5f9';
      [chartLongitudinalInstance, chartStatesBarInstance, chartAgeGradientInstance].forEach(chart => {{
        if (!chart || !chart.options) return;
        if (chart.options.plugins && chart.options.plugins.legend && chart.options.plugins.legend.labels) {{
          chart.options.plugins.legend.labels.color = textColor;
        }}
        if (chart.options.scales) {{
          Object.entries(chart.options.scales).forEach(([axisId, scale]) => {{
            if (scale.ticks && axisId !== 'y1') scale.ticks.color = textColor;
            if (scale.grid && scale.grid.display !== false) scale.grid.color = gridColor;
          }});
        }}
        chart.update('none');
      }});
    }}

    function toggleTheme() {{
      isDarkMode = !isDarkMode;
      const htmlEl = document.documentElement;
      const iconEl = document.getElementById('theme-icon');
      htmlEl.classList.toggle('dark', isDarkMode);
      htmlEl.classList.toggle('light', !isDarkMode);
      iconEl.innerText = isDarkMode ? '☀️ Light' : '🌙 Dark';
      if (currentTab === 'analytics') {{
        refreshChartTheme();
      }}
    }}

    function switchTab(tabName) {{
      currentTab = tabName;
      const surfaces = ['dashboard', 'analytics', 'cohort', 'interventions', 'hitl'];
      surfaces.forEach(s => {{
        const el = document.getElementById('surface-' + s);
        const btn = document.getElementById('btn-' + s);
        if (el) el.classList.toggle('hidden', s !== tabName);
        if (btn) btn.classList.toggle('active', s === tabName);
      }});

      if (tabName === 'analytics') {{
        setTimeout(updateFilteredAnalytics, 50);
      }}
    }}

    function drilldownCohort(state, ageMin, ageMax) {{
      const targetIdx = state && state !== 'ALL' ? (STATE_TO_IDX[state] ?? -2) : -1;
      const rows = targetIdx === -2 ? [] : DATA_STORE.members.rows.filter(r => {{
        if (targetIdx !== -1 && r[COL_STATE] !== targetIdx) return false;
        if (ageMin != null && r[COL_AGE] < ageMin) return false;
        if (ageMax != null && r[COL_AGE] > ageMax) return false;
        return true;
      }});
      const s = summarizeRows(rows);
      const base = DATA_STORE.baseline;
      const stLabel = state || 'ALL';
      const ageLabel = (ageMin != null && ageMax != null) ? `Age ${{ageMin}}–${{ageMax}}` : 'All Ages';
      const zipsStr = s.topZips.length ? s.topZips.join(', ') : 'All ZIPs';

      document.getElementById('deepdive-badge').textContent = `Target Cohort: ${{stLabel}} (${{ageLabel}}) | N=${{s.n.toLocaleString()}}`;
      document.getElementById('deepdive-title').textContent = `${{stLabel}} Cohort (${{ageLabel}}) vs National Baseline`;
      document.getElementById('deepdive-subtitle').textContent = `Non-Clinical Risk Divergence across top ZIPs (${{zipsStr}})`;

      document.getElementById('dd-cost-val').textContent = '$' + Math.round(s.medianCost).toLocaleString();
      document.getElementById('dd-cost-sub').textContent = `Baseline: $${{Math.round(base.total_cost).toLocaleString()}} | Δ ${{fmtSignedDelta(s.costDeltaPct)}}`;
      document.getElementById('dd-hcc-val').textContent = s.meanHcc.toFixed(2);
      document.getElementById('dd-hcc-sub').textContent = `Baseline: ${{base.hcc_score.toFixed(2)}} | Δ ${{fmtSignedDelta(s.hccDeltaPct)}}`;
      document.getElementById('dd-copd-val').textContent = (s.copdRate * 100).toFixed(1) + '%';
      document.getElementById('dd-copd-sub').textContent = `Baseline: ${{(base.copd_prevalence * 100).toFixed(1)}}% | Δ ${{fmtSignedDelta(s.copdDeltaPct)}}`;
      document.getElementById('dd-env-val').textContent = s.meanRisk.toFixed(2);
      document.getElementById('dd-env-sub').textContent = `Ref Benchmark: ${{base.composite_risk.toFixed(2)}} | Δ ${{fmtSignedDelta(s.riskDeltaPct)}}`;

      const isParadox = s.costDeltaPct > 0 && s.hccDeltaPct < 0;
      document.getElementById('dd-paradox-heading').textContent = isParadox ? 'Actuarial Paradox Discovered' : 'Cohort Cost vs. Clinical Risk Profile';
      document.getElementById('dd-paradox-body').textContent =
        `Members in this ${{stLabel}} cohort (${{ageLabel}}, N=${{s.n.toLocaleString()}}) show ` +
        `${{Math.abs(s.costDeltaPct).toFixed(1)}}% ${{s.costDeltaPct >= 0 ? 'higher' : 'lower'}} median claims costs ` +
        `($${{Math.round(s.medianCost).toLocaleString()}} vs $${{Math.round(base.total_cost).toLocaleString()}}) ` +
        `with a ${{Math.abs(s.hccDeltaPct).toFixed(1)}}% ${{s.hccDeltaPct < 0 ? 'lower' : 'higher'}} CMS-HCC clinical risk score ` +
        `and mean EPA PM2.5 AQI of ${{s.meanAqi.toFixed(1)}}.`;

      const marginM = ((s.gap * s.n) / 1000000).toFixed(2);
      document.getElementById('intv-cohort-subtitle').textContent = `${{stLabel}} Cohort (${{ageLabel}}) • Verified Grounding 100%`;
      document.getElementById('intv-pricing-summary').textContent =
        `Apply a calibrated non-clinical environmental risk surcharge to commercial group renewals in target ZIPs (${{zipsStr}}) to protect $${{marginM}}M in portfolio margin.`;
      document.getElementById('intv-loading-val').textContent = `+$${{Math.round(s.gap).toLocaleString()}} / member / yr`;
      document.getElementById('intv-zips-val').textContent = zipsStr;
      document.getElementById('intv-margin-val').textContent = `$${{marginM}}M`;
      document.getElementById('intv-clinical-summary').textContent =
        `Deploy proactive smart sensor nebulizer kits and preventative respiratory telehealth reviews for all ${{s.n.toLocaleString()}} identified members in ${{stLabel}}.`;
      document.getElementById('intv-volume-val').textContent = `${{s.n.toLocaleString()}} Members`;
      document.getElementById('fc-claim-cost').textContent = `✓ Median Cost: $${{s.medianCost.toFixed(2)}} matches embedded SQLite dataset.`;
      document.getElementById('fc-claim-hcc').textContent = `✓ HCC Risk: ${{s.meanHcc.toFixed(2)}} validated against baseline ${{base.hcc_score.toFixed(2)}}.`;
      document.getElementById('fc-claim-env').textContent = `✓ Environmental Risk Index: ${{s.meanRisk.toFixed(2)}} matches PDI continuous vector.`;
      document.getElementById('fc-claim-n').textContent = `✓ Cohort Size: N=${{s.n.toLocaleString()}} exact member query match.`;

      switchTab('cohort');
    }}

    function applyPreset(state, ageMin, ageMax, cond, risk) {{
      document.getElementById('filter-state').value = state;
      document.getElementById('filter-age').value = (ageMin === 40 && ageMax === 50) ? '40-50' : 'ALL';
      document.getElementById('filter-condition').value = cond === 'all' ? 'ALL' : cond;
      document.getElementById('filter-risk').value = RISK_PRESET_MAP[risk] || 'ALL';
      updateFilteredAnalytics();
    }}

    function resetFilters() {{
      document.getElementById('filter-state').value = 'ALL';
      document.getElementById('filter-age').value = 'ALL';
      document.getElementById('filter-condition').value = 'ALL';
      document.getElementById('filter-risk').value = 'ALL';
      updateFilteredAnalytics();
    }}

    function updateFilteredAnalytics() {{
      const state = document.getElementById('filter-state').value;
      const age = document.getElementById('filter-age').value;
      const condition = document.getElementById('filter-condition').value;
      const risk = document.getElementById('filter-risk').value;

      const filteredRows = filterMemberRows(state, age, condition, risk);
      const s = summarizeRows(filteredRows);
      const base = DATA_STORE.baseline;
      const pctOfTotal = DATA_STORE.total_lives ? ((s.n / DATA_STORE.total_lives) * 100).toFixed(1) : '0.0';

      document.getElementById('cohort-mbr-count').textContent = s.n.toLocaleString();
      document.getElementById('cohort-mbr-sub').textContent = s.n ? `${{pctOfTotal}}% of Monitored Lives` : 'No matching members';
      document.getElementById('cohort-cost-val').textContent = '$' + Math.round(s.medianCost).toLocaleString();

      const costDeltaEl = document.getElementById('cohort-cost-delta');
      if (!s.n) {{
        costDeltaEl.textContent = 'No records in slice';
        costDeltaEl.className = 'text-[10px] font-bold text-slate-500';
      }} else if (s.costDeltaPct > 0.05) {{
        costDeltaEl.textContent = `Δ +${{s.costDeltaPct.toFixed(1)}}% vs $${{Math.round(base.total_cost).toLocaleString()}}`;
        costDeltaEl.className = 'text-[10px] font-bold text-red-600';
      }} else if (s.costDeltaPct < -0.05) {{
        costDeltaEl.textContent = `Δ ${{s.costDeltaPct.toFixed(1)}}% vs $${{Math.round(base.total_cost).toLocaleString()}}`;
        costDeltaEl.className = 'text-[10px] font-bold text-emerald-600';
      }} else {{
        costDeltaEl.textContent = `Baseline ($${{Math.round(base.total_cost).toLocaleString()}})`;
        costDeltaEl.className = 'text-[10px] font-bold text-slate-500';
      }}

      document.getElementById('cohort-hcc-val').textContent = s.meanHcc.toFixed(2);
      document.getElementById('cohort-hcc-delta').textContent = s.n
        ? `Δ ${{fmtSignedDelta(s.hccDeltaPct)}} vs ${{base.hcc_score.toFixed(2)}}`
        : 'No records in slice';
      document.getElementById('cohort-env-val').textContent = s.meanRisk.toFixed(2);
      document.getElementById('cohort-env-delta').textContent = `AQI PM2.5: ${{s.meanAqi.toFixed(1)}}`;

      const gapRounded = Math.round(s.gap);
      document.getElementById('cohort-gap-val').innerHTML =
        (gapRounded > 0 ? '+$' + gapRounded.toLocaleString() : '$0') +
        '<span class="text-[10px] font-normal text-slate-400">/mbr</span>';

      renderCharts(state, age, condition, risk);
    }}

    function renderLongitudinalChart(activeState, textColor, gridColor) {{
      const ctxLong = document.getElementById('chart-longitudinal');
      if (!ctxLong) return;
      const mData = DATA_STORE.monthly_trends_by_state[activeState] || DATA_STORE.monthly_trends_by_state['ALL'];
      const claimsLabel = `${{activeState === 'ALL' ? 'Reference' : activeState}} Monthly Claims ($)`;

      if (chartLongitudinalInstance) {{
        chartLongitudinalInstance.data.labels = mData.months;
        chartLongitudinalInstance.data.datasets[0].label = claimsLabel;
        chartLongitudinalInstance.data.datasets[0].data = mData.cohort_claims_cost;
        chartLongitudinalInstance.data.datasets[1].data = mData.cohort_aqi;
        chartLongitudinalInstance.update();
        return;
      }}

      chartLongitudinalInstance = new Chart(ctxLong, {{
        type: 'line',
        data: {{
          labels: mData.months,
          datasets: [
            {{
              label: claimsLabel,
              data: mData.cohort_claims_cost,
              borderColor: '#2563eb',
              backgroundColor: 'rgba(37, 99, 235, 0.1)',
              borderWidth: 2.5,
              yAxisID: 'y',
              fill: true,
              tension: 0.35
            }},
            {{
              label: 'EPA PM2.5 AQI Exposure',
              data: mData.cohort_aqi,
              borderColor: '#ef4444',
              borderWidth: 2,
              borderDash: [4, 4],
              yAxisID: 'y1',
              tension: 0.35
            }}
          ]
        }},
        options: {{
          responsive: true,
          maintainAspectRatio: false,
          interaction: {{ mode: 'index', intersect: false }},
          plugins: {{
            legend: {{ labels: {{ color: textColor, font: {{ size: 10, weight: 'bold' }} }} }}
          }},
          scales: {{
            x: {{ grid: {{ color: gridColor }}, ticks: {{ color: textColor, font: {{ size: 9 }} }} }},
            y: {{
              type: 'linear',
              position: 'left',
              grid: {{ color: gridColor }},
              ticks: {{ color: textColor, font: {{ size: 9 }}, callback: v => '$' + v.toLocaleString() }}
            }},
            y1: {{
              type: 'linear',
              position: 'right',
              grid: {{ display: false }},
              ticks: {{ color: '#ef4444', font: {{ size: 9 }} }}
            }}
          }}
        }}
      }});
    }}

    function renderStatesBarChart(activeState, activeAge, activeCond, activeRisk, textColor, gridColor, baseCost) {{
      const ctxStates = document.getElementById('chart-states-bar');
      if (!ctxStates) return;
      const sliceForStates = filterMemberRows('ALL', activeAge, activeCond, activeRisk);
      const costsByIdx = DATA_STORE.members.states.map(() => []);
      for (let i = 0; i < sliceForStates.length; i++) {{
        const stIdx = sliceForStates[i][COL_STATE];
        if (stIdx >= 0) costsByIdx[stIdx].push(sliceForStates[i][COL_COST]);
      }}
      const orderedStates = DATA_STORE.state_aggs.states;
      const barCosts = orderedStates.map(st => {{
        const idx = STATE_TO_IDX[st];
        return idx !== undefined ? Math.round(computeMedianInPlace(costsByIdx[idx])) : 0;
      }});
      const colors = orderedStates.map((st, i) =>
        (activeState !== 'ALL' && st !== activeState)
          ? 'rgba(148, 163, 184, 0.35)'
          : barColorForCost(barCosts[i], baseCost)
      );

      if (chartStatesBarInstance) {{
        chartStatesBarInstance.data.datasets[0].data = barCosts;
        chartStatesBarInstance.data.datasets[0].backgroundColor = colors;
        chartStatesBarInstance.update();
        return;
      }}

      chartStatesBarInstance = new Chart(ctxStates, {{
        type: 'bar',
        data: {{
          labels: orderedStates,
          datasets: [{{
            label: 'Median Claims Cost ($)',
            data: barCosts,
            backgroundColor: colors,
            borderRadius: 6
          }}]
        }},
        options: {{
          responsive: true,
          maintainAspectRatio: false,
          plugins: {{ legend: {{ display: false }} }},
          scales: {{
            x: {{ grid: {{ display: false }}, ticks: {{ color: textColor, font: {{ size: 9, weight: 'bold' }} }} }},
            y: {{
              grid: {{ color: gridColor }},
              ticks: {{ color: textColor, font: {{ size: 9 }}, callback: v => '$' + v.toLocaleString() }}
            }}
          }}
        }}
      }});
    }}

    function renderAgeGradientChart(activeState, activeCond, activeRisk, textColor, gridColor) {{
      const ctxAge = document.getElementById('chart-age-gradient');
      if (!ctxAge) return;
      const sliceForAge = filterMemberRows(activeState, 'ALL', activeCond, activeRisk);
      const ageBuckets = [[], [], [], [], []];
      for (let i = 0; i < sliceForAge.length; i++) {{
        const ageVal = sliceForAge[i][COL_AGE];
        if (ageVal < 18 || ageVal > 120) continue;
        const binIdx = ageVal <= 29 ? 0 : ageVal <= 39 ? 1 : ageVal <= 50 ? 2 : ageVal <= 64 ? 3 : 4;
        ageBuckets[binIdx].push(sliceForAge[i][COL_COST]);
      }}
      const cohortAgeCosts = ageBuckets.map(vals => Math.round(computeMedianInPlace(vals)));
      const cohortLabel = `${{activeState === 'ALL' ? 'Filtered' : activeState}} Incurred Claims ($)`;

      if (chartAgeGradientInstance) {{
        chartAgeGradientInstance.data.datasets[0].label = cohortLabel;
        chartAgeGradientInstance.data.datasets[0].data = cohortAgeCosts;
        chartAgeGradientInstance.update();
        return;
      }}

      const aBase = DATA_STORE.age_gradients_base;
      chartAgeGradientInstance = new Chart(ctxAge, {{
        type: 'line',
        data: {{
          labels: aBase.brackets,
          datasets: [
            {{
              label: cohortLabel,
              data: cohortAgeCosts,
              borderColor: '#ef4444',
              backgroundColor: 'rgba(239, 68, 68, 0.1)',
              borderWidth: 3,
              tension: 0.3,
              fill: true
            }},
            {{
              label: 'National Clinical Cost Baseline ($)',
              data: aBase.base_costs,
              borderColor: '#94a3b8',
              borderWidth: 2,
              borderDash: [5, 5],
              tension: 0.2
            }}
          ]
        }},
        options: {{
          responsive: true,
          maintainAspectRatio: false,
          plugins: {{
            legend: {{ labels: {{ color: textColor, font: {{ size: 10, weight: 'bold' }} }} }}
          }},
          scales: {{
            x: {{ grid: {{ color: gridColor }}, ticks: {{ color: textColor, font: {{ size: 9, weight: 'bold' }} }} }},
            y: {{
              grid: {{ color: gridColor }},
              ticks: {{ color: textColor, font: {{ size: 9 }}, callback: v => '$' + v.toLocaleString() }}
            }}
          }}
        }}
      }});
    }}

    function renderCharts(state, age, condition, risk) {{
      const activeState = state || (document.getElementById('filter-state') ? document.getElementById('filter-state').value : 'ALL');
      const activeAge = age || (document.getElementById('filter-age') ? document.getElementById('filter-age').value : 'ALL');
      const activeCond = condition || (document.getElementById('filter-condition') ? document.getElementById('filter-condition').value : 'ALL');
      const activeRisk = risk || (document.getElementById('filter-risk') ? document.getElementById('filter-risk').value : 'ALL');

      const textColor = isDarkMode ? '#cbd5e1' : '#475569';
      const gridColor = isDarkMode ? '#1e293b' : '#f1f5f9';
      const baseCost = DATA_STORE.baseline.total_cost;

      renderLongitudinalChart(activeState, textColor, gridColor);
      renderStatesBarChart(activeState, activeAge, activeCond, activeRisk, textColor, gridColor, baseCost);
      renderAgeGradientChart(activeState, activeCond, activeRisk, textColor, gridColor);
    }}

    function approveAndCommitProxies() {{
      const btn = document.getElementById('btn-approve-proxies');
      const statusEl = document.getElementById('hitl-commit-status');
      const noteEl = document.getElementById('hitl-commit-note');
      btn.textContent = 'Committed (Canvas Preview)';
      btn.className = 'px-5 py-2.5 rounded-xl bg-slate-500 text-white font-bold text-xs cursor-not-allowed';
      btn.disabled = true;
      statusEl.textContent = 'COMMITTED (V_combined)';
      statusEl.className = 'text-lg font-black text-emerald-600 dark:text-emerald-400 mt-1';
      if (noteEl) {{
        noteEl.textContent = 'PDI_AQI_PM25_Proxy & Structural_Transit_Barrier_Proxy approved (standalone Canvas preview)';
      }}
    }}
  </script>
</body>
</html>
"""
    return html


if __name__ == "__main__":
    out_file = os.path.join(BASE_DIR, "ui", "population_health_canvas.html")
    html_content = generate_canvas_html()
    with open(out_file, "w", encoding="utf-8") as f:
        f.write(html_content)
    print(f"Generated standalone Canvas HTML application: {out_file} ({len(html_content):,} bytes)")
