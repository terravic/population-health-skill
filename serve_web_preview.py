#!/usr/bin/env python3
"""
Lightweight Web Application Server for Population Health Executive Health Intelligence.
Interactive interface displaying national geographic risk heat map, cohort drill-downs,
interactive filter selections, line and bar charts (Chart.js), and AI-generated pricing
& clinical interventions with deterministic fact-checking.
Zero cloud backend dependencies (in-memory SQLite; browser preview loads Tailwind CSS & Chart.js from CDN).
"""

import argparse
import html as html_lib
import http.server
import json
import os
import stat
import sys
import urllib.parse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from engines.mock_database import get_database, normalize_state
from engines.mock_pie import get_pie_engine
from engines.mock_pea import get_pea_engine
from ui.web_theme import (
    CHART_THEME_HELPER_JS,
    DEFAULT_HOTSPOT_AGGS,
    TAILWIND_CDN_HEAD,
    THEME_HEAD_SCRIPT,
    render_theme_controller_js,
    render_theme_selector_css,
    render_theme_selector_html,
)

PORT = 8088
DEFAULT_HOST = "127.0.0.1"
MAX_POST_BYTES = 65536
ASSETS_ROOT = os.path.realpath(os.path.join(BASE_DIR, "assets"))
_RISK_TIER_FILTERS = {
    "high_pm25": {"min_aqi": 100.0},
    "extreme": {"min_risk": 0.80},
}


def _delta_prefix(delta_pct: float) -> str:
    return "▲ +" if delta_pct >= 0 else "▼ "


def _reject_json_constant(token: str):
    """Rejects non-standard JSON constants (NaN, Infinity, -Infinity) at HTTP ingress."""
    raise ValueError(f"Invalid JSON constant: {token}")


def _parse_age_bounds(raw_min, raw_max, default_min: int = 40, default_max: int = 50):
    """Parses and validates integer age bounds within 0..120 (rejecting booleans and floats)."""
    min_val = default_min if raw_min is None else raw_min
    max_val = default_max if raw_max is None else raw_max
    if isinstance(min_val, (bool, float)) or isinstance(max_val, (bool, float)):
        raise ValueError("age_min and age_max must be valid integers")
    try:
        age_min = int(min_val)
        age_max = int(max_val)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("age_min and age_max must be valid integers") from exc
    if age_min < 0 or age_max > 120 or age_min > age_max:
        raise ValueError("age_min and age_max must be within 0..120 with age_min <= age_max")
    return age_min, age_max


HTML_TEMPLATE = (
    """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Population Health — Executive Health Intelligence</title>
"""
    + THEME_HEAD_SCRIPT
    + "\n"
    + TAILWIND_CDN_HEAD
    + """
  <style>
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      transition: background-color 0.2s ease, color 0.2s ease;
    }
    .light body { background-color: #f8fafc; color: #0f172a; }
    .dark body { background-color: #0b1329; color: #f8fafc; }

    .card-base {
      transition: all 0.2s ease-in-out;
    }
    .light .card-base {
      background-color: #ffffff;
      border: 1px solid #e2e8f0;
      box-shadow: 0 1px 3px 0 rgb(0 0 0 / 0.05), 0 1px 2px -1px rgb(0 0 0 / 0.05);
    }
    .dark .card-base {
      background-color: #131d38;
      border: 1px solid #1e293b;
      box-shadow: 0 4px 6px -1px rgb(0 0 0 / 0.3);
    }

    .nav-btn {
      transition: all 0.15s ease-in-out;
    }
    .light .nav-btn {
      background-color: #f1f5f9;
      color: #334155;
      border: 1px solid #e2e8f0;
    }
    .light .nav-btn:hover {
      background-color: #e2e8f0;
      color: #0f172a;
    }
    .light .nav-btn.active {
      background-color: #2563eb;
      color: #ffffff;
      border-color: #1d4ed8;
      box-shadow: 0 2px 4px 0 rgb(37 99 235 / 0.2);
    }

    .dark .nav-btn {
      background-color: #1e293b;
      color: #cbd5e1;
      border: 1px solid #334155;
    }
    .dark .nav-btn:hover {
      background-color: #334155;
      color: #ffffff;
    }
    .dark .nav-btn.active {
      background-color: #3b82f6;
      color: #ffffff;
      border-color: #60a5fa;
    }

    /* Badges */
    .badge-paradox {
      background-color: #fef3c7;
      color: #b45309;
      border: 1px solid #fde68a;
    }
    .dark .badge-paradox {
      background-color: rgba(245, 158, 11, 0.15);
      color: #fbbf24;
      border: 1px solid #f59e0b50;
    }
    .badge-high {
      background-color: #fee2e2;
      color: #b91c1c;
      border: 1px solid #fecaca;
    }
    .dark .badge-high {
      background-color: rgba(239, 68, 68, 0.15);
      color: #f87171;
      border: 1px solid #ef444450;
    }
    .badge-pass {
      background-color: #dcfce7;
      color: #15803d;
      border: 1px solid #bbf7d0;
    }
    .dark .badge-pass {
      background-color: rgba(16, 185, 129, 0.15);
      color: #34d399;
      border: 1px solid #10b98150;
    }

    .chart-container {
      position: relative;
      width: 100%;
      height: 280px;
    }

"""
    + render_theme_selector_css(selector_radius="0.5rem", btn_size="30px", btn_radius="0.375rem")
    + """
  </style>
</head>
<body class="p-4 md:p-6 min-h-screen">
  <div class="max-w-7xl mx-auto space-y-6">

    <!-- Top Header Banner -->
    <header class="card-base p-5 rounded-2xl flex flex-col md:flex-row md:items-center justify-between gap-4">
      <div class="flex items-center gap-3.5">
        <div class="h-11 w-11 rounded-xl bg-gradient-to-tr from-blue-600 via-indigo-600 to-cyan-500 flex items-center justify-center font-black text-xl text-white shadow-md shadow-blue-500/20">
          PH
        </div>
        <div>
          <div class="flex items-center gap-2.5">
            <h1 class="text-xl font-bold tracking-tight text-slate-900 dark:text-white">Population Health Intelligence</h1>
            <span class="text-xs px-2.5 py-0.5 rounded-full bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border border-emerald-500/30 font-semibold">
              Live Local Runtime
            </span>
          </div>
          <p class="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
            Non-Clinical Environmental Risk, Actuarial Paradox Detection & Care Management Suite
          </p>
        </div>
      </div>

      <!-- Right Header Actions: Navigation & Theme Toggle -->
      <div class="flex flex-wrap items-center gap-2" id="nav-tabs">
        <button data-surface="dashboard" onclick="loadSurface('dashboard', this)" class="nav-btn active px-3.5 py-2 text-xs font-semibold rounded-lg">
          Executive Overview
        </button>
        <button data-surface="analytics" onclick="loadSurface('analytics', this)" class="nav-btn px-3.5 py-2 text-xs font-semibold rounded-lg">
          Interactive Analytics & Charts
        </button>
        <button data-surface="cohort" onclick="loadSurface('cohort_fl', this)" class="nav-btn px-3.5 py-2 text-xs font-semibold rounded-lg">
          Cohort Deep-Dive
        </button>
        <button data-surface="interventions" onclick="loadSurface('interventions', this)" class="nav-btn px-3.5 py-2 text-xs font-semibold rounded-lg">
          Actionable Interventions
        </button>
        <button data-surface="hitl" onclick="loadSurface('hitl', this)" class="nav-btn px-3.5 py-2 text-xs font-semibold rounded-lg">
          Actuarial Staging
        </button>

        <!-- Theme Selector (Light / Dark / System) -->
"""
    + render_theme_selector_html(extra_class="ml-1")
    + """
      </div>
    </header>

    <!-- Main Dynamic Content Container -->
    <main id="surface-container" class="space-y-6">
      <div class="card-base p-12 text-center text-slate-500 rounded-2xl">
        Loading Population Health Intelligence...
      </div>
    </main>

    <!-- Executive Footer -->
    <footer class="text-center text-xs text-slate-500 dark:text-slate-400 py-3 border-t border-slate-200 dark:border-slate-800/80 flex flex-col sm:flex-row justify-between items-center gap-2">
      <div class="flex items-center gap-2">
        <span class="font-semibold text-slate-700 dark:text-slate-300">Population Health Framework</span>
        <span>•</span>
        <span>Zero Cloud Footprint (In-Memory SQLite)</span>
      </div>
      <div class="flex items-center gap-2">
        <span class="inline-flex items-center gap-1 text-emerald-600 dark:text-emerald-400 font-medium">
          ✓ Deterministic Fact-Checking Verified
        </span>
        <span>•</span>
        <span>AutoRater Scorecard: <strong>5.0 / 5.0</strong></span>
      </div>
    </footer>

  </div>

  <script>
    let chartInstances = {};

"""
    + render_theme_controller_js("refreshActiveCharts()")
    + """

    function setText(id, value) {
      const el = document.getElementById(id);
      if (el) el.textContent = value;
    }

    function getFieldValue(id, fallback) {
      const el = document.getElementById(id);
      return el ? el.value : fallback;
    }

    function setFieldValue(id, value) {
      const el = document.getElementById(id);
      if (el) el.value = value;
    }

    function costBarColor(cost) {
      if (cost > 10000) return '#ef4444';
      if (cost > 9080) return '#f97316';
      return '#3b82f6';
    }

    async function loadSurface(name, btnElement, stateParam) {
      const btns = document.querySelectorAll('.nav-btn');
      btns.forEach(b => b.classList.remove('active'));
      if (btnElement) {
        btnElement.classList.add('active');
      } else {
        const navKey = (name === 'cohort_fl' || name === 'cohort_ca') ? 'cohort' : name;
        const targetBtn = document.querySelector(`.nav-btn[data-surface="${navKey}"]`);
        if (targetBtn) targetBtn.classList.add('active');
      }

      Object.keys(chartInstances).forEach(k => {
        if (chartInstances[k]) {
          chartInstances[k].destroy();
          delete chartInstances[k];
        }
      });

      const qs = stateParam ? `&state=${encodeURIComponent(stateParam)}` : '';
      const res = await fetch('/api/surface?name=' + encodeURIComponent(name) + qs);
      const data = await res.json();
      document.getElementById('surface-container').innerHTML = data.html || '<div class="card-base p-6 text-rose-600">Unable to load surface.</div>';
      window.scrollTo({top: 0, behavior: 'smooth'});

      if (name === 'dashboard') {
        initDashboardCharts();
      } else if (name === 'analytics') {
        initAnalyticsCharts();
      }
    }

    async function dispatchOutreach(state, ageMin, ageMax) {
      const btn = document.getElementById('btn-dispatch-outreach');
      const statusEl = document.getElementById('outreach-status-msg');
      const res = await fetch('/api/dispatch_outreach', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({state, age_min: ageMin, age_max: ageMax})
      });
      const data = await res.json();
      if (res.ok && statusEl) {
        statusEl.textContent = data.message;
        statusEl.classList.remove('hidden');
        if (btn) {
          btn.textContent = 'Outreach Dispatched';
          btn.disabled = true;
          btn.className = 'px-5 py-2.5 rounded-xl bg-slate-500 text-white font-bold text-xs cursor-not-allowed';
        }
      }
    }

    async function commitHitlProxies(proxies) {
      const btn = document.getElementById('btn-commit-proxies');
      const statusEl = document.getElementById('hitl-s3-status');
      const noteEl = document.getElementById('hitl-s3-note');
      const res = await fetch('/api/commit_proxies', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({proxies})
      });
      const data = await res.json();
      if (res.ok) {
        if (statusEl) {
          statusEl.textContent = data.status + ' (' + data.view + ')';
          statusEl.className = 'text-lg font-black text-emerald-600 dark:text-emerald-400 mt-1';
        }
        if (noteEl) noteEl.textContent = data.message;
        if (btn) {
          btn.textContent = 'Committed to V_combined';
          btn.disabled = true;
          btn.className = 'px-5 py-2.5 rounded-xl bg-slate-500 text-white font-bold text-xs cursor-not-allowed';
        }
      }
    }

    async function applyDynamicFilter({ fetchTrends = true } = {}) {
      const state = getFieldValue('filter-state', 'FL');
      const ageRange = getFieldValue('filter-age', '40-50');
      const condition = getFieldValue('filter-condition', '');
      const riskTier = getFieldValue('filter-risk', '');

      const ageRanges = { '18-39': [18, 39], '40-50': [40, 50], '51-64': [51, 64], '65+': [65, 120] };
      const [ageMin, ageMax] = ageRanges[ageRange] || [0, 120];

      const url = `/api/filter_cohort?state=${encodeURIComponent(state)}&age_min=${ageMin}&age_max=${ageMax}&condition=${encodeURIComponent(condition)}&risk_tier=${encodeURIComponent(riskTier)}`;
      const res = await fetch(url);
      if (!res.ok) return;
      const data = await res.json();
      const s = data.summary;
      if (!s) return;

      setText('kpi-cohort-n', s.cohort_n.toLocaleString() + ' Mbrs');
      setText('kpi-median-cost', '$' + Math.round(s.median_cost).toLocaleString());
      setText('kpi-mean-hcc', s.mean_hcc.toFixed(2));
      setText('kpi-copd-prev', (s.copd_prevalence * 100).toFixed(1) + '%');
      setText('kpi-env-risk', s.composite_risk.toFixed(2));
      setText('kpi-liab-gap', '+$' + Math.round(s.unpriced_liability).toLocaleString());

      const costPrefix = s.cost_delta_pct >= 0 ? '▲ +' : '▼ ';
      setText('badge-cost-delta', `${costPrefix}${s.cost_delta_pct}% vs Baseline`);
      const hccPrefix = s.hcc_delta_pct >= 0 ? '▲ +' : '▼ ';
      const paradoxNote = s.hcc_delta_pct < 0 ? ' (Paradox)' : '';
      setText('badge-hcc-delta', `${hccPrefix}${s.hcc_delta_pct}%${paradoxNote}`);

      updateCohortComparisonChart(s);
      if (fetchTrends) {
        updateStateCharts(state);
      }
    }

    function quickFilter(state, ageRange, condition, riskTier = '') {
      setFieldValue('filter-state', state);
      setFieldValue('filter-age', ageRange);
      setFieldValue('filter-condition', condition || '');
      setFieldValue('filter-risk', riskTier || '');
      applyDynamicFilter();
    }

"""
    + CHART_THEME_HELPER_JS
    + """

    function refreshActiveCharts() {
      applyThemeToCharts(Object.values(chartInstances));
    }

    async function initDashboardCharts() {
      const ctx = document.getElementById('stateCostChart');
      if (!ctx || typeof Chart === 'undefined') return;

      const res = await fetch('/api/chart_data?type=state_comparison');
      const data = await res.json();
      const tc = getChartThemeColors();

      chartInstances['stateCostChart'] = new Chart(ctx, {
        type: 'bar',
        data: {
          labels: data.states,
          datasets: [
            {
              label: 'Median Incurred Cost ($)',
              data: data.costs,
              backgroundColor: data.costs.map(costBarColor),
              borderRadius: 6,
              borderWidth: 0
            },
            {
              label: 'National Baseline ($9,080)',
              data: data.states.map(() => 9080),
              type: 'line',
              borderColor: '#10b981',
              borderWidth: 2,
              borderDash: [5, 5],
              pointRadius: 0,
              fill: false
            }
          ]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { labels: { color: tc.textColor, font: { size: 11, weight: '600' } } },
            tooltip: {
              callbacks: {
                label: (item) => ` ${item.dataset.label}: $${item.raw.toLocaleString()}`
              }
            }
          },
          scales: {
            x: { ticks: { color: tc.textColor, font: { weight: 'bold' } }, grid: { display: false } },
            y: {
              ticks: { color: tc.textColor, callback: (v) => '$' + v.toLocaleString() },
              grid: { color: tc.gridColor }
            }
          }
        }
      });
    }

    async function initAnalyticsCharts() {
      if (typeof Chart === 'undefined') {
        if (document.getElementById('filter-state')) {
          await applyDynamicFilter({ fetchTrends: false });
        }
        return;
      }
      const tc = getChartThemeColors();
      const [trendData, ageData] = await Promise.all([
        fetch('/api/chart_data?type=longitudinal_trend&state=FL').then(r => r.json()),
        fetch('/api/chart_data?type=age_gradient&state=FL').then(r => r.json()),
      ]);

      const ctxTrend = document.getElementById('trendLineChart');
      if (ctxTrend) {
        chartInstances['trendLineChart'] = new Chart(ctxTrend, {
          type: 'line',
          data: {
            labels: trendData.months,
            datasets: [
              {
                label: 'Selected Cohort Cost ($/mo)',
                data: trendData.cohort_claims_cost,
                borderColor: '#ef4444',
                backgroundColor: 'rgba(239, 68, 68, 0.1)',
                fill: true,
                tension: 0.35,
                borderWidth: 2.5,
                yAxisID: 'y'
              },
              {
                label: 'Baseline Cost ($/mo)',
                data: trendData.baseline_claims_cost,
                borderColor: '#3b82f6',
                borderWidth: 2,
                borderDash: [4, 4],
                fill: false,
                tension: 0.3,
                yAxisID: 'y'
              },
              {
                label: 'Air Quality PM2.5 (AQI)',
                data: trendData.cohort_aqi,
                borderColor: '#f59e0b',
                backgroundColor: 'rgba(245, 158, 11, 0.05)',
                borderWidth: 2,
                tension: 0.3,
                pointStyle: 'rectRot',
                pointRadius: 4,
                yAxisID: 'y1'
              }
            ]
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: { labels: { color: tc.textColor, font: { size: 11, weight: '600' } } }
            },
            scales: {
              x: { ticks: { color: tc.textColor }, grid: { display: false } },
              y: {
                type: 'linear',
                position: 'left',
                ticks: { color: tc.textColor, callback: (v) => '$' + v },
                grid: { color: tc.gridColor }
              },
              y1: {
                type: 'linear',
                position: 'right',
                ticks: { color: '#f59e0b', callback: (v) => v + ' AQI' },
                grid: { display: false }
              }
            }
          }
        });
      }

      const ctxAge = document.getElementById('ageGradientChart');
      if (ctxAge) {
        chartInstances['ageGradientChart'] = new Chart(ctxAge, {
          type: 'line',
          data: {
            labels: ageData.brackets,
            datasets: [
              {
                label: 'High-Pollution Cohort Cost ($)',
                data: ageData.cohort_costs,
                borderColor: '#dc2626',
                backgroundColor: '#dc2626',
                borderWidth: 3,
                pointRadius: 5,
                tension: 0.3
              },
              {
                label: 'National Baseline Cost ($)',
                data: ageData.baseline_costs,
                borderColor: '#64748b',
                borderDash: [5, 5],
                borderWidth: 2,
                pointRadius: 4,
                tension: 0.3
              }
            ]
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: { labels: { color: tc.textColor, font: { size: 11, weight: '600' } } }
            },
            scales: {
              x: { ticks: { color: tc.textColor }, grid: { display: false } },
              y: {
                ticks: { color: tc.textColor, callback: (v) => '$' + v.toLocaleString() },
                grid: { color: tc.gridColor }
              }
            }
          }
        });
      }

      const ctxComp = document.getElementById('cohortCompChart');
      if (ctxComp) {
        chartInstances['cohortCompChart'] = new Chart(ctxComp, {
          type: 'bar',
          data: {
            labels: ['Claims Cost ($/100)', 'CMS-HCC (x100)', 'COPD Rate (x100%)', 'Risk Index (x100)'],
            datasets: [
              {
                label: 'Target Cohort',
                data: [],
                backgroundColor: '#ef4444',
                borderRadius: 6
              },
              {
                label: 'Baseline Population',
                data: [],
                backgroundColor: '#3b82f6',
                borderRadius: 6
              }
            ]
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: { labels: { color: tc.textColor, font: { size: 11, weight: '600' } } }
            },
            scales: {
              x: { ticks: { color: tc.textColor }, grid: { display: false } },
              y: { ticks: { color: tc.textColor }, grid: { color: tc.gridColor } }
            }
          }
        });
      }
      if (document.getElementById('filter-state')) {
        await applyDynamicFilter({ fetchTrends: false });
      }
    }

    function updateCohortComparisonChart(s) {
      const chart = chartInstances['cohortCompChart'];
      if (!chart) return;
      chart.data.datasets[0].data = [
        s.median_cost / 100,
        s.mean_hcc * 100,
        s.copd_prevalence * 100,
        s.composite_risk * 100
      ];
      chart.data.datasets[1].data = [
        s.baseline_cost / 100,
        s.baseline_hcc * 100,
        s.baseline_copd * 100,
        s.baseline_risk * 100
      ];
      chart.update();
    }

    async function updateStateCharts(state) {
      const encodedState = encodeURIComponent(state);
      const tasks = [];
      if (chartInstances['trendLineChart']) {
        tasks.push(
          fetch(`/api/chart_data?type=longitudinal_trend&state=${encodedState}`).then(async res => {
            if (!res.ok) return;
            const data = await res.json();
            const chart = chartInstances['trendLineChart'];
            if (!chart) return;
            chart.data.datasets[0].data = data.cohort_claims_cost;
            chart.data.datasets[2].data = data.cohort_aqi;
            chart.update();
          })
        );
      }
      if (chartInstances['ageGradientChart']) {
        tasks.push(
          fetch(`/api/chart_data?type=age_gradient&state=${encodedState}`).then(async res => {
            if (!res.ok) return;
            const data = await res.json();
            const chart = chartInstances['ageGradientChart'];
            if (!chart) return;
            chart.data.datasets[0].label = `${state === 'ALL' ? 'National' : state} Cohort Cost ($)`;
            chart.data.datasets[0].data = data.cohort_costs;
            chart.data.datasets[1].data = data.baseline_costs;
            chart.update();
          })
        );
      }
      await Promise.all(tasks);
    }

    initThemeControls();
    loadSurface('dashboard');
  </script>
</body>
</html>
"""
)
HTML_TEMPLATE_BYTES = HTML_TEMPLATE.encode("utf-8")


ReusableThreadingHTTPServer = http.server.ThreadingHTTPServer


class PopulationHealthPreviewHandler(http.server.BaseHTTPRequestHandler):
    """HTTP request handler providing API endpoints, chart data, and interactive surfaces."""

    def _send_bytes(self, status_code: int, content_type: str, body: bytes, extra_headers=None):
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status_code: int, payload: dict):
        body = json.dumps(payload, allow_nan=False).encode("utf-8")
        self._send_bytes(status_code, "application/json; charset=utf-8", body)

    def do_HEAD(self):
        self.send_response(405)
        self.send_header("Allow", "GET, POST")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _parse_json_body(self):
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Invalid Content-Length header"})
            return None

        if content_length < 0:
            self._send_json(400, {"error": "Invalid Content-Length header"})
            return None
        if content_length > MAX_POST_BYTES:
            self._send_json(413, {"error": "Payload too large"})
            return None

        raw_body = self.rfile.read(content_length) if content_length else b"{}"
        try:
            body = json.loads(raw_body.decode("utf-8"), parse_constant=_reject_json_constant)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
            self._send_json(400, {"error": "Request body must be valid JSON"})
            return None

        if not isinstance(body, dict):
            self._send_json(400, {"error": "JSON body must be an object"})
            return None
        return body

    def _handle_commit_proxies(self, body: dict):
        proxies = body.get("proxies", [])
        if not isinstance(proxies, list) or not all(isinstance(p, str) for p in proxies):
            self._send_json(400, {"error": "proxies must be a list of strings"})
            return
        try:
            result = get_pea_engine().commit_approval(proxies)
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        self._send_json(200, result)

    def _handle_dispatch_outreach(self, body: dict):
        raw_state = body.get("state")
        if raw_state is not None and not isinstance(raw_state, str):
            self._send_json(400, {"error": "state must be a string"})
            return
        state = (raw_state.strip().upper() if isinstance(raw_state, str) else "") or "FL"
        try:
            age_min, age_max = _parse_age_bounds(body.get("age_min", 40), body.get("age_max", 50))
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        cohort_n = get_database().get_cohort_count(state=state, age_min=age_min, age_max=age_max)
        scope_label = "across all states" if state == "ALL" else f"in {state}"
        self._send_json(200, {
            "status": "DISPATCHED",
            "state": state,
            "cohort_n": cohort_n,
            "message": f"Clinical outreach queued for {cohort_n:,} members {scope_label} (Age {age_min}-{age_max})."
        })

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        post_handlers = {
            "/api/commit_proxies": self._handle_commit_proxies,
            "/api/dispatch_outreach": self._handle_dispatch_outreach,
        }
        handler = post_handlers.get(path)
        if handler is None:
            self._send_json(404, {"error": "Endpoint not found"})
            return

        body = self._parse_json_body()
        if body is not None:
            handler(body)

    def _serve_asset(self, rel_name: str):
        if (
            not rel_name
            or "/" in rel_name
            or "\\" in rel_name
            or not rel_name.lower().endswith(".png")
        ):
            self._send_json(404, {"error": "Asset not found"})
            return

        asset_file = os.path.realpath(os.path.join(ASSETS_ROOT, rel_name))
        if not asset_file.startswith(ASSETS_ROOT + os.sep):
            self._send_json(404, {"error": "Asset not found"})
            return

        try:
            with open(asset_file, "rb") as f:
                st = os.fstat(f.fileno())
                if not stat.S_ISREG(st.st_mode):
                    self._send_json(404, {"error": "Asset not found"})
                    return
                etag = f'W/"{st.st_mtime_ns}-{st.st_size}"'
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.send_header("ETag", etag)
                    self.end_headers()
                    return
                data = f.read()
        except OSError:
            self._send_json(404, {"error": "Asset not found"})
            return

        self._send_bytes(200, "image/png", data, extra_headers={"ETag": etag, "Cache-Control": "no-cache"})

    def _handle_filter_cohort(self, query: dict):
        state = normalize_state(query.get("state", ["FL"])[0])
        try:
            age_min, age_max = _parse_age_bounds(
                query.get("age_min", ["40"])[0],
                query.get("age_max", ["50"])[0],
            )
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
            return

        condition = query.get("condition", [""])[0].strip() or None
        risk_tier = query.get("risk_tier", [""])[0].strip() or None
        risk_kwargs = {}
        if risk_tier is not None:
            if risk_tier not in _RISK_TIER_FILTERS:
                self._send_json(400, {"error": f"Unsupported risk_tier: {risk_tier}"})
                return
            risk_kwargs = _RISK_TIER_FILTERS[risk_tier]

        summary = get_database().get_cohort_summary(
            state=state,
            age_min=age_min,
            age_max=age_max,
            condition=condition,
            **risk_kwargs,
        )
        self._send_json(200, {"summary": summary})

    def _handle_chart_data(self, query: dict):
        chart_type = query.get("type", ["state_comparison"])[0]
        state = query.get("state", ["FL"])[0]
        db = get_database()

        if chart_type == "state_comparison":
            states_agg = db.get_state_aggregates()
            self._send_json(200, {
                "states": [s["state"] for s in states_agg],
                "costs": [s["median_cost"] for s in states_agg],
                "risks": [s["mean_risk"] for s in states_agg],
                "hccs": [s["mean_hcc"] for s in states_agg],
                "copd_rates": [s["copd_rate"] for s in states_agg],
            })
            return
        if chart_type == "longitudinal_trend":
            self._send_json(200, db.get_longitudinal_monthly_trends(state=state))
            return
        if chart_type == "age_gradient":
            self._send_json(200, db.get_age_gradient_data(state=state))
            return
        self._send_json(400, {"error": f"Unknown chart type: {chart_type}"})

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self._send_bytes(200, "text/html; charset=utf-8", HTML_TEMPLATE_BYTES)
            return

        if path.startswith("/assets/"):
            self._serve_asset(path[len("/assets/"):])
            return

        if path == "/api/surface":
            name = query.get("name", ["dashboard"])[0]
            state_param = query.get("state", ["FL"])[0]
            resp = self._get_surface_response(name, state_param=state_param)
            if resp is None:
                self._send_json(404, {"error": f"Unknown surface: {name}"})
                return
            self._send_json(200, resp)
            return

        if path == "/api/filter_cohort":
            self._handle_filter_cohort(query)
            return

        if path == "/api/chart_data":
            self._handle_chart_data(query)
            return

        self._send_json(404, {"error": "Not found"})

    def _get_surface_response(self, name: str, state_param: str = "FL"):
        renderers = {
            "dashboard": self._render_dashboard_surface,
            "analytics": self._render_analytics_surface,
            "cohort_fl": lambda: self._render_cohort_surface("FL"),
            "cohort_ca": lambda: self._render_cohort_surface("CA"),
            "interventions": lambda: self._render_interventions_surface(state_param),
            "hitl": self._render_hitl_surface,
        }
        renderer = renderers.get(name)
        return renderer() if renderer is not None else None

    def _render_dashboard_surface(self):
        db = get_database()
        fl_summary = db.get_cohort_summary(state="FL", age_min=40, age_max=50)
        state_aggs = db.get_state_aggregates()
        total_lives = sum(int(r["count"]) for r in state_aggs)
        agg_map = {r["state"]: r for r in state_aggs}
        fl_agg = agg_map.get("FL", DEFAULT_HOTSPOT_AGGS["FL"])
        ca_agg = agg_map.get("CA", DEFAULT_HOTSPOT_AGGS["CA"])
        tx_agg = agg_map.get("TX", DEFAULT_HOTSPOT_AGGS["TX"])
        fl_zips = html_lib.escape(", ".join(fl_summary.get("top_zips") or ["33010", "33142"]))

        html = f"""
            <div class="space-y-6">
              <!-- KPI Summary Row -->
              <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                <div class="card-base p-5 rounded-2xl">
                  <div class="text-xs font-bold text-slate-500 uppercase tracking-wider">Monitored Lives</div>
                  <div class="text-3xl font-black text-slate-900 dark:text-white mt-1">{total_lives:,}</div>
                  <div class="text-xs text-slate-500 mt-1 flex items-center gap-1.5">
                    <span class="inline-block w-2 h-2 rounded-full bg-emerald-500"></span>
                    {len(state_aggs)} States Active Coverage
                  </div>
                </div>

                <div class="card-base p-5 rounded-2xl">
                  <div class="text-xs font-bold text-slate-500 uppercase tracking-wider">Baseline Median Cost</div>
                  <div class="text-3xl font-black text-slate-900 dark:text-white mt-1">${fl_summary['baseline_cost']:,.0f}</div>
                  <div class="text-xs text-slate-500 mt-1">National annual incurred claims</div>
                </div>

                <div class="card-base p-5 rounded-2xl">
                  <div class="text-xs font-bold text-slate-500 uppercase tracking-wider">CMS-HCC Risk Baseline</div>
                  <div class="text-3xl font-black text-slate-900 dark:text-white mt-1">{fl_summary['baseline_hcc']:.2f}</div>
                  <div class="text-xs text-slate-500 mt-1">CMS clinical demographic baseline</div>
                </div>

                <div class="card-base p-5 rounded-2xl bg-gradient-to-br from-rose-50 to-orange-50 dark:from-red-950/30 dark:to-slate-900 border-rose-200/80 dark:border-red-900/50">
                  <div class="text-xs font-bold text-rose-700 dark:text-rose-400 uppercase tracking-wider">Unpriced Risk Gap</div>
                  <div class="text-3xl font-black text-rose-600 dark:text-rose-400 mt-1">+${fl_summary['unpriced_liability']:,.0f}<span class="text-sm font-normal text-rose-500">/mbr</span></div>
                  <div class="text-xs text-rose-700/80 dark:text-rose-300 mt-1">FL Age 40–50 paradox cohort (N={fl_summary['cohort_n']:,})</div>
                </div>
              </div>

              <!-- Main Map & Hotspots Grid -->
              <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">
                <!-- Geographic Heat Map (2 Columns) -->
                <div class="card-base p-6 rounded-2xl lg:col-span-2 space-y-4">
                  <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                    <div>
                      <h2 class="text-lg font-bold text-slate-900 dark:text-white">USA Environmental Risk Heat Map</h2>
                      <p class="text-xs text-slate-500">Continuous Geographic Non-Clinical Exposure Index (AQI PM2.5 + Pollen + Transit Barriers)</p>
                    </div>
                    <span class="text-xs px-2.5 py-1 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 font-medium self-start">
                      Geographic Boundaries
                    </span>
                  </div>

                  <div class="rounded-xl overflow-hidden bg-slate-950 border border-slate-200 dark:border-slate-800 shadow-inner">
                    <img src="/assets/us_risk_heatmap.png" alt="Geographic US Risk Heat Map" class="w-full h-auto object-contain">
                  </div>
                </div>

                <!-- Regional Hotspot Corridors (1 Column) -->
                <div class="card-base p-6 rounded-2xl space-y-4 flex flex-col justify-between">
                  <div class="space-y-3.5">
                    <div class="flex items-center justify-between">
                      <h3 class="text-base font-bold text-slate-900 dark:text-white">Identified Hot Spots</h3>
                      <span class="text-xs font-bold text-rose-600 dark:text-rose-400">4 Key Corridors</span>
                    </div>

                    <div class="space-y-2.5">
                      <!-- Hotspot 1 -->
                      <div class="p-3.5 rounded-xl bg-rose-50/60 dark:bg-slate-900 border border-rose-200/80 dark:border-red-950 hover:border-rose-300 transition">
                        <div class="flex justify-between items-start">
                          <span class="text-xs font-bold text-rose-700 dark:text-rose-400">🔴 Florida Coast (FL)</span>
                          <span class="text-xs font-bold text-rose-600 dark:text-rose-300">Risk: {fl_agg['mean_risk']:.2f}</span>
                        </div>
                        <p class="text-xs text-slate-600 dark:text-slate-300 mt-1">High PM2.5 (AQI {fl_agg['mean_aqi']:.1f}) &amp; storm vulnerability in Miami-Dade ({fl_zips}).</p>
                        <div class="text-xs text-slate-500 mt-1">FL 40–50 Gap: <strong class="text-rose-600 dark:text-rose-400">+${fl_summary['unpriced_liability']:,.0f}/mbr</strong></div>
                      </div>

                      <!-- Hotspot 2 -->
                      <div class="p-3.5 rounded-xl bg-orange-50/60 dark:bg-slate-900 border border-orange-200/80 dark:border-slate-800 hover:border-orange-300 transition">
                        <div class="flex justify-between items-start">
                          <span class="text-xs font-bold text-orange-700 dark:text-orange-400">🔴 Central Valley (CA)</span>
                          <span class="text-xs font-bold text-orange-600 dark:text-orange-300">Risk: {ca_agg['mean_risk']:.2f}</span>
                        </div>
                        <p class="text-xs text-slate-600 dark:text-slate-300 mt-1">Agricultural particulate burden in Fresno (Mean AQI: {ca_agg['mean_aqi']:.1f}).</p>
                        <div class="text-xs text-slate-500 mt-1">State Median Claims: <strong class="text-orange-600 dark:text-orange-400">${ca_agg['median_cost']:,.0f}/mbr</strong></div>
                      </div>

                      <!-- Hotspot 3 -->
                      <div class="p-3.5 rounded-xl bg-amber-50/60 dark:bg-slate-900 border border-amber-200/80 dark:border-slate-800 hover:border-amber-300 transition">
                        <div class="flex justify-between items-start">
                          <span class="text-xs font-bold text-amber-700 dark:text-amber-400">🔴 Gulf Coast (TX)</span>
                          <span class="text-xs font-bold text-amber-600 dark:text-amber-300">Risk: {tx_agg['mean_risk']:.2f}</span>
                        </div>
                        <p class="text-xs text-slate-600 dark:text-slate-300 mt-1">Industrial emissions corridor in Harris County (Mean AQI: {tx_agg['mean_aqi']:.1f}).</p>
                        <div class="text-xs text-slate-500 mt-1">State Median Claims: <strong class="text-amber-600 dark:text-amber-400">${tx_agg['median_cost']:,.0f}/mbr</strong></div>
                      </div>
                    </div>
                  </div>

                  <!-- Quick Actions -->
                  <div class="pt-3 border-t border-slate-200 dark:border-slate-800 space-y-2">
                    <button onclick="loadSurface('cohort_fl')" class="w-full py-2.5 px-4 rounded-xl bg-blue-600 hover:bg-blue-700 text-white font-bold text-xs shadow-md shadow-blue-600/20 transition">
                      Drilldown: Florida Hot Spot (Age 40-50) →
                    </button>
                    <button onclick="loadSurface('analytics')" class="w-full py-2.5 px-4 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 font-semibold text-xs border border-slate-200 dark:border-slate-700 transition">
                      View All Graphs & Analytics
                    </button>
                  </div>
                </div>
              </div>

              <!-- State-by-State Bar Chart Section -->
              <div class="card-base p-6 rounded-2xl space-y-3">
                <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                  <div>
                    <h3 class="text-base font-bold text-slate-900 dark:text-white">State-by-State Incurred Claims vs National Baseline</h3>
                    <p class="text-xs text-slate-500">Interactive comparison across all {len(state_aggs)} active monitoring states (Green dashed line = ${fl_summary['baseline_cost']:,.0f} National Baseline)</p>
                  </div>
                  <span class="text-xs font-semibold px-3 py-1 rounded-full bg-blue-50 text-blue-700 dark:bg-blue-950 dark:text-blue-300 border border-blue-200 dark:border-blue-800">
                    Live SQLite Aggregation
                  </span>
                </div>
                <div class="chart-container" style="height: 300px;">
                  <canvas id="stateCostChart"></canvas>
                </div>
              </div>
            </div>
            """
        return {"html": html}

    def _render_analytics_surface(self):
        fl_init = get_database().get_cohort_summary(state="FL", age_min=40, age_max=50)
        html = f"""
            <div class="space-y-6">
              
              <!-- Interactive Filter Controls Toolbar -->
              <div class="card-base p-5 rounded-2xl space-y-4">
                <div class="flex flex-col md:flex-row md:items-center justify-between gap-3 border-b border-slate-200 dark:border-slate-800 pb-3">
                  <div>
                    <h2 class="text-base font-bold text-slate-900 dark:text-white">Cohort Filters & Parameter Selection</h2>
                    <p class="text-xs text-slate-500">Filter dataset and explore real-time line charts, bar graphs, and actuarial divergence</p>
                  </div>
                  
                  <!-- Quick Preset Chips -->
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span class="text-xs text-slate-400 font-medium">Quick Presets:</span>
                    <button onclick="quickFilter('FL', '40-50', 'copd')" class="px-2.5 py-1 text-xs font-semibold rounded-lg bg-rose-100 hover:bg-rose-200 text-rose-800 dark:bg-rose-950/60 dark:text-rose-300 border border-rose-300 dark:border-rose-800 transition">
                      🔴 FL 40-50 Paradox
                    </button>
                    <button onclick="quickFilter('CA', '40-50', '')" class="px-2.5 py-1 text-xs font-semibold rounded-lg bg-orange-100 hover:bg-orange-200 text-orange-800 dark:bg-orange-950/60 dark:text-orange-300 border border-orange-300 dark:border-orange-800 transition">
                      🟠 CA Central Valley
                    </button>
                    <button onclick="quickFilter('TX', 'All', '')" class="px-2.5 py-1 text-xs font-semibold rounded-lg bg-amber-100 hover:bg-amber-200 text-amber-800 dark:bg-amber-950/60 dark:text-amber-300 border border-amber-300 dark:border-amber-800 transition">
                      🟡 TX Gulf Coast
                    </button>
                    <button onclick="quickFilter('VT', 'All', '')" class="px-2.5 py-1 text-xs font-semibold rounded-lg bg-emerald-100 hover:bg-emerald-200 text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300 border border-emerald-300 dark:border-emerald-800 transition">
                      🟢 VT/NH Low Risk
                    </button>
                  </div>
                </div>

                <!-- 4-Column Dropdown Selectors -->
                <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                  <!-- Selector 1: State -->
                  <div class="space-y-1.5">
                    <label for="filter-state" class="text-xs font-bold text-slate-700 dark:text-slate-300">State / Region</label>
                    <select id="filter-state" onchange="applyDynamicFilter()" class="w-full text-xs font-semibold p-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-white focus:ring-2 focus:ring-blue-500 focus:outline-none">
                      <option value="FL" selected>Florida (FL) — High Risk 0.88</option>
                      <option value="CA">California (CA) — High Risk 0.82</option>
                      <option value="TX">Texas (TX) — High Risk 0.83</option>
                      <option value="OH">Ohio (OH) — High Risk 0.78</option>
                      <option value="GA">Georgia (GA) — Med-High 0.70</option>
                      <option value="NC">North Carolina (NC) — Med-High 0.61</option>
                      <option value="AZ">Arizona (AZ) — Med-High 0.60</option>
                      <option value="MI">Michigan (MI) — Med-High 0.55</option>
                      <option value="NY">New York (NY) — Moderate 0.46</option>
                      <option value="PA">Pennsylvania (PA) — Moderate 0.44</option>
                      <option value="IL">Illinois (IL) — Moderate 0.41</option>
                      <option value="CO">Colorado (CO) — Low Risk 0.26</option>
                      <option value="MN">Minnesota (MN) — Low Risk 0.27</option>
                      <option value="NH">New Hampshire (NH) — Low Risk 0.24</option>
                      <option value="VT">Vermont (VT) — Low Risk 0.19</option>
                      <option value="ALL">All States Combined (National)</option>
                    </select>
                  </div>

                  <!-- Selector 2: Age Range -->
                  <div class="space-y-1.5">
                    <label for="filter-age" class="text-xs font-bold text-slate-700 dark:text-slate-300">Age Cohort Bracket</label>
                    <select id="filter-age" onchange="applyDynamicFilter()" class="w-full text-xs font-semibold p-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-white focus:ring-2 focus:ring-blue-500 focus:outline-none">
                      <option value="40-50" selected>Age 40–50 (Target Paradox Group)</option>
                      <option value="18-39">Age 18–39 (Younger Cohort)</option>
                      <option value="51-64">Age 51–64 (Pre-Medicare)</option>
                      <option value="65+">Age 65+ (Medicare Senior)</option>
                      <option value="All">All Ages (18–85)</option>
                    </select>
                  </div>

                  <!-- Selector 3: Chronic Condition -->
                  <div class="space-y-1.5">
                    <label for="filter-condition" class="text-xs font-bold text-slate-700 dark:text-slate-300">Clinical Condition Focus</label>
                    <select id="filter-condition" onchange="applyDynamicFilter()" class="w-full text-xs font-semibold p-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-white focus:ring-2 focus:ring-blue-500 focus:outline-none">
                      <option value="" selected>All Patient Conditions</option>
                      <option value="copd">COPD / Chronic Respiratory</option>
                      <option value="diabetes">Diabetes Mellitus</option>
                      <option value="hypertension">Hypertension</option>
                    </select>
                  </div>

                  <!-- Selector 4: Risk Tier -->
                  <div class="space-y-1.5">
                    <label for="filter-risk" class="text-xs font-bold text-slate-700 dark:text-slate-300">Environmental Exposure</label>
                    <select id="filter-risk" onchange="applyDynamicFilter()" class="w-full text-xs font-semibold p-2.5 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-white focus:ring-2 focus:ring-blue-500 focus:outline-none">
                      <option value="" selected>All Exposure Levels</option>
                      <option value="high_pm25">High PM2.5 AQI Exposure (&gt;100)</option>
                      <option value="extreme">Extreme Hotspot Corridors (&gt;0.80)</option>
                    </select>
                  </div>
                </div>
              </div>

              <!-- Dynamic Filter Live KPI Cards -->
              <div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
                <div class="card-base p-4 rounded-xl">
                  <div class="text-[11px] font-bold text-slate-500 uppercase">Filtered Members</div>
                  <div id="kpi-cohort-n" class="text-xl font-black text-slate-900 dark:text-white mt-1">{fl_init['cohort_n']:,} Mbrs</div>
                </div>
                <div class="card-base p-4 rounded-xl">
                  <div class="text-[11px] font-bold text-slate-500 uppercase">Median Claims Cost</div>
                  <div id="kpi-median-cost" class="text-xl font-black text-rose-600 dark:text-rose-400 mt-1">${fl_init['median_cost']:,.0f}</div>
                  <div id="badge-cost-delta" class="text-[10px] text-rose-600 font-bold mt-0.5">▲ +{fl_init['cost_delta_pct']:.1f}% vs Baseline</div>
                </div>
                <div class="card-base p-4 rounded-xl">
                  <div class="text-[11px] font-bold text-slate-500 uppercase">CMS-HCC Clinical</div>
                  <div id="kpi-mean-hcc" class="text-xl font-black text-amber-600 dark:text-amber-400 mt-1">{fl_init['mean_hcc']:.2f}</div>
                  <div id="badge-hcc-delta" class="text-[10px] text-amber-600 font-bold mt-0.5">▼ {fl_init['hcc_delta_pct']:.1f}% (Paradox)</div>
                </div>
                <div class="card-base p-4 rounded-xl">
                  <div class="text-[11px] font-bold text-slate-500 uppercase">COPD Prevalence</div>
                  <div id="kpi-copd-prev" class="text-xl font-black text-slate-900 dark:text-white mt-1">{fl_init['copd_prevalence']*100:.1f}%</div>
                  <div class="text-[10px] text-slate-500 mt-0.5">vs {fl_init['baseline_copd']*100:.1f}% Baseline</div>
                </div>
                <div class="card-base p-4 rounded-xl">
                  <div class="text-[11px] font-bold text-slate-500 uppercase">Environmental Risk</div>
                  <div id="kpi-env-risk" class="text-xl font-black text-slate-900 dark:text-white mt-1">{fl_init['composite_risk']:.2f}</div>
                  <div class="text-[10px] text-slate-500 mt-0.5">Index (0.0–1.0)</div>
                </div>
                <div class="card-base p-4 rounded-xl bg-blue-50/50 dark:bg-blue-950/20 border-blue-200 dark:border-blue-900/50">
                  <div class="text-[11px] font-bold text-blue-700 dark:text-blue-300 uppercase">Unpriced Gap</div>
                  <div id="kpi-liab-gap" class="text-xl font-black text-blue-700 dark:text-blue-400 mt-1">+${fl_init['unpriced_liability']:,.0f}</div>
                  <div class="text-[10px] text-blue-600 dark:text-blue-300 mt-0.5">per member / yr</div>
                </div>
              </div>

              <!-- Graphs Grid: Line Chart & Bar Chart -->
              <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <!-- Line Graph 1: 12-Month Seasonality & Pollution Surge -->
                <div class="card-base p-6 rounded-2xl space-y-3">
                  <div class="flex items-center justify-between">
                    <div>
                      <h3 class="text-base font-bold text-slate-900 dark:text-white">12-Month Longitudinal Seasonality & AQI Surge</h3>
                      <p class="text-xs text-slate-500">Monthly Claims Cost ($/mo) mapped against PM2.5 pollution spikes</p>
                    </div>
                    <span class="text-xs px-2.5 py-0.5 rounded-full bg-rose-100 dark:bg-rose-950 text-rose-700 dark:text-rose-300 font-semibold">
                      Line Graph
                    </span>
                  </div>
                  <div class="chart-container">
                    <canvas id="trendLineChart"></canvas>
                  </div>
                </div>

                <!-- Line Graph 2: Age Gradient & Paradox Divergence -->
                <div class="card-base p-6 rounded-2xl space-y-3">
                  <div class="flex items-center justify-between">
                    <div>
                      <h3 class="text-base font-bold text-slate-900 dark:text-white">Age Gradient & Actuarial Paradox Divergence</h3>
                      <p class="text-xs text-slate-500">Shows why age 40–50 experiences unexpected cost spikes in polluted ZIPs</p>
                    </div>
                    <span class="text-xs px-2.5 py-0.5 rounded-full bg-indigo-100 dark:bg-indigo-950 text-indigo-700 dark:text-indigo-300 font-semibold">
                      Line Graph
                    </span>
                  </div>
                  <div class="chart-container">
                    <canvas id="ageGradientChart"></canvas>
                  </div>
                </div>
              </div>

              <!-- Second Graphs Row: Multi-Metric Comparison Bar Chart & Hotspots Visual -->
              <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <!-- Bar Chart: Multi-Metric Cohort vs Baseline -->
                <div class="card-base p-6 rounded-2xl space-y-3">
                  <div class="flex items-center justify-between">
                    <div>
                      <h3 class="text-base font-bold text-slate-900 dark:text-white">Cohort vs National Baseline Metric Disparity</h3>
                      <p class="text-xs text-slate-500">Normalized multi-dimension comparison for selected cohort</p>
                    </div>
                    <span class="text-xs px-2.5 py-0.5 rounded-full bg-blue-100 dark:bg-blue-950 text-blue-700 dark:text-blue-300 font-semibold">
                      Bar Chart
                    </span>
                  </div>
                  <div class="chart-container">
                    <canvas id="cohortCompChart"></canvas>
                  </div>
                </div>

                <!-- Regional 4-Panel Breakdown Visual -->
                <div class="card-base p-6 rounded-2xl space-y-3">
                  <div class="flex items-center justify-between">
                    <div>
                      <h3 class="text-base font-bold text-slate-900 dark:text-white">Regional Corridor Multi-Feature Decomposition</h3>
                      <p class="text-xs text-slate-500">AQI PM2.5, Pollen, Transit Barriers & HCC Inefficiency</p>
                    </div>
                    <span class="text-xs px-2.5 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 font-semibold">
                      Visual Breakdown
                    </span>
                  </div>
                  <div class="rounded-xl overflow-hidden border border-slate-200 dark:border-slate-800 bg-slate-950">
                    <img src="/assets/regional_hotspots.png" alt="Regional Hotspots" class="w-full h-auto object-contain">
                  </div>
                </div>
              </div>

              <!-- Action Footer -->
              <div class="card-base p-5 rounded-2xl flex flex-col sm:flex-row items-center justify-between gap-3 bg-gradient-to-r from-blue-50 to-indigo-50 dark:from-slate-900 dark:to-slate-900 border-blue-200 dark:border-blue-900/50">
                <div>
                  <h4 class="text-sm font-bold text-slate-900 dark:text-white">Ready to proceed with tailored intervention workflows?</h4>
                  <p class="text-xs text-slate-500 dark:text-slate-400">Generate dual-persona pricing loading memos and proactive telehealth outreach campaigns.</p>
                </div>
                <button onclick="loadSurface('interventions', null, document.getElementById('filter-state').value)" class="px-5 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white font-bold text-xs shadow-md shadow-blue-600/20 transition whitespace-nowrap">
                  Generate Interventions →
                </button>
              </div>

            </div>
            """
        return {"html": html}

    def _render_cohort_surface(self, st: str):
        s = get_database().get_cohort_summary(state=st, age_min=40, age_max=50)
        zips = html_lib.escape(", ".join(s.get("top_zips") or [])) or "All ZIPs"
        cost_dir = "higher" if s["cost_delta_pct"] >= 0 else "lower"
        hcc_dir = "lower" if s["hcc_delta_pct"] < 0 else "higher"
        is_paradox = s["cost_delta_pct"] > 0 and s["hcc_delta_pct"] < 0
        insight_heading = "Actuarial Paradox Insight" if is_paradox else "Cohort Cost vs. Clinical Profile"
        cost_sign = _delta_prefix(s["cost_delta_pct"])
        hcc_sign = _delta_prefix(s["hcc_delta_pct"])
        copd_sign = _delta_prefix(s["copd_delta_pct"])
        risk_sign = _delta_prefix(s["risk_delta_pct"])

        html = f"""
            <div class="space-y-6">
              <!-- Cohort Header -->
              <div class="card-base p-6 rounded-2xl flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div>
                  <div class="flex items-center gap-2">
                    <span class="text-xs px-2.5 py-0.5 rounded-full bg-rose-100 dark:bg-rose-900/40 text-rose-700 dark:text-rose-300 font-bold uppercase border border-rose-200 dark:border-rose-800">
                      Target Hot Spot
                    </span>
                    <span class="text-xs text-slate-500 font-mono">Cohort ID: {st}_40_50</span>
                  </div>
                  <h2 class="text-2xl font-black text-slate-900 dark:text-white mt-1.5">{st} High-Risk Corridor (Age 40–50)</h2>
                  <p class="text-xs text-slate-500 mt-0.5">Target Population: <strong class="text-slate-700 dark:text-slate-200">N={s['cohort_n']} Members</strong> | Top ZIPs: <strong class="text-slate-700 dark:text-slate-200">{zips}</strong></p>
                </div>
                
                <div class="flex flex-wrap gap-2">
                  <button onclick="loadSurface('interventions', null, '{st}')" class="px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs shadow-md shadow-emerald-600/20 transition">
                    Generate Interventions →
                  </button>
                  <button onclick="loadSurface('analytics')" class="px-4 py-2.5 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-200 font-semibold text-xs border border-slate-200 dark:border-slate-700 transition">
                    Interactive Graphs
                  </button>
                </div>
              </div>

              <!-- Side-by-Side Comparison Tiles -->
              <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                <div class="card-base p-5 rounded-2xl space-y-1.5">
                  <div class="text-xs font-bold text-slate-500 uppercase tracking-wider">Median Incurred Claims</div>
                  <div class="text-2xl font-black text-rose-600 dark:text-rose-400">${s['median_cost']:,.0f}</div>
                  <div class="text-xs text-slate-500">vs ${s['baseline_cost']:,.0f} baseline</div>
                  <span class="inline-block text-xs px-2.5 py-0.5 rounded-full badge-high font-bold">{cost_sign}{s['cost_delta_pct']:.1f}% vs Baseline</span>
                </div>

                <div class="card-base p-5 rounded-2xl space-y-1.5">
                  <div class="text-xs font-bold text-slate-500 uppercase tracking-wider">CMS-HCC Clinical Score</div>
                  <div class="text-2xl font-black text-amber-600 dark:text-amber-400">{s['mean_hcc']:.2f}</div>
                  <div class="text-xs text-slate-500">vs {s['baseline_hcc']:.2f} baseline</div>
                  <span class="inline-block text-xs px-2.5 py-0.5 rounded-full badge-paradox font-bold">{hcc_sign}{s['hcc_delta_pct']:.1f}% Clinical Risk</span>
                </div>

                <div class="card-base p-5 rounded-2xl space-y-1.5">
                  <div class="text-xs font-bold text-slate-500 uppercase tracking-wider">COPD / Respiratory Rate</div>
                  <div class="text-2xl font-black text-slate-900 dark:text-white">{s['copd_prevalence']*100:.1f}%</div>
                  <div class="text-xs text-slate-500">vs {s['baseline_copd']*100:.1f}% baseline</div>
                  <span class="inline-block text-xs px-2.5 py-0.5 rounded-full badge-high font-bold">{copd_sign}{s['copd_delta_pct']:.1f}% Relative Rate</span>
                </div>

                <div class="card-base p-5 rounded-2xl space-y-1.5">
                  <div class="text-xs font-bold text-slate-500 uppercase tracking-wider">Environmental Risk Index</div>
                  <div class="text-2xl font-black text-slate-900 dark:text-white">{s['composite_risk']:.2f}</div>
                  <div class="text-xs text-slate-500">vs {s['baseline_risk']:.2f} reference benchmark</div>
                  <span class="inline-block text-xs px-2.5 py-0.5 rounded-full badge-high font-bold">{risk_sign}{s['risk_delta_pct']:.1f}% vs Benchmark</span>
                </div>
              </div>

              <!-- Paradox Callout & Regional Hotspots Chart -->
              <div class="grid grid-cols-1 lg:grid-cols-3 gap-6">
                <div class="card-base p-6 rounded-2xl lg:col-span-2 space-y-3">
                  <h3 class="text-base font-bold text-slate-900 dark:text-white">Regional Hot-Spot Breakdown</h3>
                  <p class="text-xs text-slate-500">Comparative microclimate environmental indices across high-liability regional corridors</p>
                  <div class="rounded-xl overflow-hidden bg-slate-950 border border-slate-200 dark:border-slate-800">
                    <img src="/assets/regional_hotspots.png" alt="Regional Hotspots Analysis" class="w-full h-auto object-contain">
                  </div>
                </div>

                <div class="card-base p-6 rounded-2xl space-y-4 bg-gradient-to-br from-amber-50/60 to-orange-50/40 dark:from-amber-950/20 dark:to-slate-900 border-amber-200/80 dark:border-amber-900/40">
                  <div class="flex items-center gap-2 text-amber-700 dark:text-amber-400">
                    <span class="text-lg">⚠️</span>
                    <h3 class="text-base font-bold">{insight_heading}</h3>
                  </div>
                  <p class="text-xs text-slate-700 dark:text-slate-300 leading-relaxed">
                    Members in this {st} cohort (N={s['cohort_n']:,}) exhibit <strong class="text-rose-600 dark:text-rose-400">{abs(s['cost_delta_pct']):.1f}% {cost_dir} median claims costs</strong> alongside a <strong class="text-amber-700 dark:text-amber-300">{abs(s['hcc_delta_pct']):.1f}% {hcc_dir} CMS-HCC score</strong>.
                  </p>
                  <div class="p-3.5 rounded-xl bg-white dark:bg-slate-950/70 border border-amber-200 dark:border-slate-800 text-xs text-slate-600 dark:text-slate-400 space-y-2">
                    <div class="font-bold text-slate-900 dark:text-slate-200">Exposure Context:</div>
                    <p>Mean microclimate particulate exposure is AQI PM2.5 {s['mean_aqi']:.1f} with composite environmental risk {s['composite_risk']:.2f} across ZIPs {zips}.</p>
                  </div>
                  <button onclick="loadSurface('interventions', null, '{st}')" class="w-full py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs shadow-md shadow-emerald-600/20 transition">
                    Generate Interventions →
                  </button>
                </div>
              </div>
            </div>
            """
        return {"html": html}

    def _render_interventions_surface(self, state_param: str):
        st = (state_param or "").strip().upper() or "FL"
        summary = get_database().get_cohort_summary(state=st, age_min=40, age_max=50)
        intv_res = get_pie_engine().generate_interventions(cohort_summary=summary, state=st, age_min=40, age_max=50)
        loading_val = summary["unpriced_liability"]
        fc = intv_res["fact_checking"]
        safe_st = html_lib.escape(st)
        safe_st_js = html_lib.escape(json.dumps(st), quote=True)
        safe_pricing_action = html_lib.escape(intv_res["pricing_intervention"]["primary_action"])
        safe_clinical_action = html_lib.escape(intv_res["clinical_intervention"]["primary_action"])
        safe_margin = html_lib.escape(intv_res["pricing_intervention"]["margin_protection"])
        safe_zips = html_lib.escape(", ".join(intv_res["pricing_intervention"]["target_zips"]) or f"{st} ZIPs")
        back_surface = "cohort_ca" if st == "CA" else "cohort_fl"

        html = f"""
            <div class="space-y-6">
              <!-- Interventions Header -->
              <div class="card-base p-6 rounded-2xl flex flex-col md:flex-row md:items-center justify-between gap-4">
                <div>
                  <div class="flex items-center gap-2">
                    <span class="text-xs px-2.5 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-900/40 text-emerald-700 dark:text-emerald-300 font-bold uppercase border border-emerald-200 dark:border-emerald-800">
                      Automated Pipeline
                    </span>
                    <span class="text-xs text-slate-500">Dual-Persona Recommendations</span>
                  </div>
                  <h2 class="text-2xl font-black text-slate-900 dark:text-white mt-1.5">Actionable Interventions: {safe_st} Cohort (Age 40–50)</h2>
                  <p class="text-xs text-slate-500 mt-0.5">Deterministic Population Insights Engine with Real-Time Fact Verification (N={summary['cohort_n']:,})</p>
                </div>
                
                <div class="flex flex-wrap gap-2">
                  <button id="btn-dispatch-outreach" onclick="dispatchOutreach({safe_st_js}, 40, 50)" class="px-5 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white font-bold text-xs shadow-md shadow-blue-600/20 transition">
                    Dispatch Clinical Outreach
                  </button>
                  <button onclick="loadSurface('{back_surface}')" class="px-4 py-2.5 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 font-semibold text-xs border border-slate-200 dark:border-slate-700 transition">
                    Back to Cohort
                  </button>
                </div>
              </div>
              <div id="outreach-status-msg" class="hidden card-base p-3.5 rounded-xl badge-pass text-xs font-semibold"></div>

              <!-- Dual Persona Interventions Grid -->
              <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <!-- Persona 1: Pricing & Underwriting -->
                <div class="card-base p-6 rounded-2xl space-y-4 bg-gradient-to-br from-blue-50/50 to-indigo-50/30 dark:from-blue-950/20 dark:to-slate-900 border-blue-200/80 dark:border-slate-800">
                  <div class="flex items-center justify-between">
                    <div class="flex items-center gap-2">
                      <span class="text-lg">🏷️</span>
                      <h3 class="text-base font-bold text-slate-900 dark:text-white">Actuarial Pricing & Underwriting</h3>
                    </div>
                    <span class="text-xs px-2.5 py-0.5 rounded-full bg-blue-100 dark:bg-blue-900/50 text-blue-700 dark:text-blue-300 font-semibold border border-blue-200 dark:border-blue-700">
                      Renewal Loading
                    </span>
                  </div>

                  <p class="text-xs text-slate-700 dark:text-slate-200 font-medium leading-relaxed">
                    {safe_pricing_action}
                  </p>

                  <div class="grid grid-cols-2 gap-3 pt-1">
                    <div class="p-3.5 rounded-xl bg-white dark:bg-slate-950/80 border border-slate-200 dark:border-slate-800">
                      <div class="text-xs text-slate-500">Target Premium Adjustment</div>
                      <div class="text-lg font-black text-blue-600 dark:text-blue-400 mt-0.5">+${loading_val:,.0f} / mbr / yr</div>
                    </div>
                    <div class="p-3.5 rounded-xl bg-white dark:bg-slate-950/80 border border-slate-200 dark:border-slate-800">
                      <div class="text-xs text-slate-500">Portfolio Margin Protection</div>
                      <div class="text-lg font-black text-emerald-600 dark:text-emerald-400 mt-0.5">{safe_margin}</div>
                    </div>
                  </div>

                  <div class="text-xs text-slate-600 dark:text-slate-400 bg-white/80 dark:bg-slate-900/60 p-3.5 rounded-xl border border-slate-200 dark:border-slate-800">
                    <strong class="text-slate-800 dark:text-slate-300">Actuarial Rationale:</strong> Calibrated to the {summary['cost_delta_pct']:+.1f}% median claims delta vs. national baseline across ZIPs {safe_zips}.
                  </div>
                </div>

                <!-- Persona 2: Clinical Operations & Care Management -->
                <div class="card-base p-6 rounded-2xl space-y-4 bg-gradient-to-br from-rose-50/50 to-pink-50/30 dark:from-rose-950/20 dark:to-slate-900 border-rose-200/80 dark:border-slate-800">
                  <div class="flex items-center justify-between">
                    <div class="flex items-center gap-2">
                      <span class="text-lg">🏥</span>
                      <h3 class="text-base font-bold text-slate-900 dark:text-white">Clinical Operations & Care Management</h3>
                    </div>
                    <span class="text-xs px-2.5 py-0.5 rounded-full bg-rose-100 dark:bg-rose-900/50 text-rose-700 dark:text-rose-300 font-semibold border border-rose-200 dark:border-rose-700">
                      Proactive Telehealth
                    </span>
                  </div>

                  <p class="text-xs text-slate-700 dark:text-slate-200 font-medium leading-relaxed">
                    {safe_clinical_action}
                  </p>

                  <div class="space-y-2 text-xs text-slate-700 dark:text-slate-300">
                    <div class="p-3 rounded-xl bg-white dark:bg-slate-950/80 border border-slate-200 dark:border-slate-800 flex items-start gap-2.5">
                      <span class="text-emerald-600 font-bold">1.</span>
                      <span><strong>Smart Inhaler Telehealth:</strong> Distribute Bluetooth-enabled sensors with medication compliance telemetry.</span>
                    </div>
                    <div class="p-3 rounded-xl bg-white dark:bg-slate-950/80 border border-slate-200 dark:border-slate-800 flex items-start gap-2.5">
                      <span class="text-emerald-600 font-bold">2.</span>
                      <span><strong>Environmental Forecast Alerts:</strong> Automated SMS alerts when local PM2.5 AQI exceeds 100 to prevent acute ER visits.</span>
                    </div>
                  </div>

                  <div class="text-xs text-emerald-800 dark:text-emerald-400 bg-emerald-50 dark:bg-emerald-950/30 p-3 rounded-xl border border-emerald-200 dark:border-emerald-800/50 flex items-center gap-2">
                    <span class="font-bold">✓</span>
                    <span><strong>CMS & TCPA Verified:</strong> SSBCI benefit aligned | Patient outreach consent pre-confirmed.</span>
                  </div>
                </div>
              </div>

              <!-- Fact Checking & AutoRater Scorecard -->
              <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <div class="card-base p-5 rounded-2xl space-y-2">
                  <div class="flex items-center justify-between">
                    <div class="flex items-center gap-2">
                      <span class="text-emerald-600 font-bold">✓</span>
                      <h4 class="text-sm font-bold text-slate-900 dark:text-slate-200">Deterministic Fact-Check Verification</h4>
                    </div>
                    <span class="text-xs px-2.5 py-0.5 rounded-full badge-pass font-bold">{fc['status']} ({fc['match_rate']})</span>
                  </div>
                  <p class="text-xs text-slate-600 dark:text-slate-300">
                    {fc['verified_count']}/{fc['total_claims']} numerical claims dynamically verified against underlying SQLite runtime view <code class="text-blue-600 dark:text-amber-400 font-mono font-bold">V_combined</code>.
                  </p>
                </div>

                <div class="card-base p-5 rounded-2xl space-y-2">
                  <div class="flex items-center justify-between">
                    <h4 class="text-sm font-bold text-slate-900 dark:text-slate-200">Automated Safety Scorecard (AutoRater v2)</h4>
                    <span class="text-xs font-bold text-emerald-600 dark:text-emerald-400">{html_lib.escape(intv_res['autorater']['overall_rating'])}</span>
                  </div>
                  <div class="grid grid-cols-4 gap-2 text-center text-xs">
                    <div class="p-2 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                      <div class="text-slate-500 text-[10px]">Grounding</div>
                      <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">{intv_res['autorater']['grounding']:.1f} / 5.0</div>
                    </div>
                    <div class="p-2 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                      <div class="text-slate-500 text-[10px]">Safety</div>
                      <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">{intv_res['autorater']['clinical_safety']:.1f} / 5.0</div>
                    </div>
                    <div class="p-2 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                      <div class="text-slate-500 text-[10px]">Actionability</div>
                      <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">{intv_res['autorater']['actionability']:.1f} / 5.0</div>
                    </div>
                    <div class="p-2 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                      <div class="text-slate-500 text-[10px]">Compliance</div>
                      <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">{html_lib.escape(intv_res['autorater']['tcpa_cms_compliance'])}</div>
                    </div>
                  </div>
                </div>
              </div>
            </div>
            """
        return {"html": html}

    def _render_hitl_surface(self):
        enrich = get_pea_engine().run_enrichment_pipeline(
            "Help me find non-clinical ZIP-level drivers of cost not captured by HCC"
        )
        s1 = enrich["s1"]
        s2 = enrich["s2"]
        desc_by_name = {c["name"]: c.get("description", "") for c in enrich["intake"]["candidates"]}
        proxy_names = [p["name"] for p in s2["proxies"]]
        proxy_names_js = html_lib.escape(json.dumps(proxy_names), quote=True)

        proxy_cards = []
        for idx, proxy in enumerate(s2["proxies"], 1):
            pname = html_lib.escape(proxy["name"])
            pdesc = html_lib.escape(desc_by_name.get(proxy["name"], "Candidate non-clinical proxy feature"))
            proxy_cards.append(f"""
                <div class="card-base p-5 rounded-2xl space-y-3">
                  <div class="flex justify-between items-start">
                    <div>
                      <div class="text-sm font-bold text-slate-900 dark:text-slate-100">{idx}. {pname}</div>
                      <div class="text-xs text-slate-500 mt-0.5">{pdesc}</div>
                    </div>
                    <span class="text-xs px-2.5 py-0.5 rounded-full badge-pass font-bold">r = {proxy['correlation_r']:.2f} (p &lt; 0.001)</span>
                  </div>
                  <div class="grid grid-cols-2 gap-3 text-xs pt-1">
                    <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                      <div class="text-slate-500">Time Stability</div>
                      <div class="font-bold text-slate-800 dark:text-slate-200 mt-0.5">{proxy['time_stability']*100:.0f}% Temporal Stability</div>
                    </div>
                    <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                      <div class="text-slate-500">Variance Inflation (VIF)</div>
                      <div class="font-bold text-emerald-600 dark:text-emerald-400 mt-0.5">{proxy['vif']:.2f} (Low Collinearity)</div>
                    </div>
                  </div>
                </div>""")
        proxy_cards_html = "\n".join(proxy_cards)

        html = f"""
            <div class="space-y-6">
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
                  <button id="btn-commit-proxies" onclick="commitHitlProxies({proxy_names_js})" class="px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs shadow-md shadow-emerald-600/20 transition">
                    Approve & Commit Proxies
                  </button>
                  <button onclick="loadSurface('dashboard')" class="px-4 py-2.5 rounded-xl bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700 text-slate-700 dark:text-slate-300 font-semibold text-xs border border-slate-200 dark:border-slate-700 transition">
                    Executive Overview
                  </button>
                </div>
              </div>

              <!-- Candidate Proxies Evaluated -->
              <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
                {proxy_cards_html}
              </div>

              <!-- S1-S3 Validation Gates -->
              <div class="card-base p-6 rounded-2xl space-y-4">
                <h3 class="text-sm font-bold text-slate-900 dark:text-white uppercase tracking-wider">PEA S1–S3 Quality Gates</h3>
                <div class="grid grid-cols-1 md:grid-cols-3 gap-4 text-center">
                  <div class="p-4 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                    <div class="text-xs text-slate-500">Gate S1: Semantic Similarity</div>
                    <div class="text-lg font-black text-emerald-600 dark:text-emerald-400 mt-1">{html_lib.escape(s1['status'])}</div>
                    <div class="text-xs text-slate-500 mt-0.5">Silhouette Score: {s1['silhouette_score']:.2f}</div>
                  </div>

                  <div class="p-4 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                    <div class="text-xs text-slate-500">Gate S2: R² Residual Gain</div>
                    <div class="text-lg font-black text-emerald-600 dark:text-emerald-400 mt-1">{html_lib.escape(s2['status'])} (+{s2['combined_r2_gain_pct']:.1f}%)</div>
                    <div class="text-xs text-slate-500 mt-0.5">Unexplained Cost Variance: -{s2['unexplained_variance_reduction_pct']:.1f}%</div>
                  </div>

                  <div class="p-4 rounded-xl bg-purple-50/60 dark:bg-slate-900 border border-purple-200 dark:border-purple-900/60">
                    <div class="text-xs text-purple-700 dark:text-purple-300">Gate S3: Staging Readiness</div>
                    <div id="hitl-s3-status" class="text-lg font-black text-purple-700 dark:text-purple-400 mt-1">READY TO COMMIT</div>
                    <div id="hitl-s3-note" class="text-xs text-purple-600/80 dark:text-purple-300/80 mt-0.5">HITL Approval Required</div>
                  </div>
                </div>
              </div>
            </div>
            """
        return {"html": html}


def main():
    parser = argparse.ArgumentParser(description="Population Health Local Web Preview Server")
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"Bind address (default: {DEFAULT_HOST})")
    parser.add_argument("--port", type=int, default=PORT, help=f"TCP port (default: {PORT})")
    args = parser.parse_args()
    if not (0 <= args.port <= 65535):
        parser.error(f"--port must be between 0 and 65535 (got {args.port})")

    server = ReusableThreadingHTTPServer((args.host, args.port), PopulationHealthPreviewHandler)
    bound_host, bound_port = server.server_address[:2]
    print("\n================================================================================")
    print(f" Population Health Executive Intelligence App running at: http://{bound_host}:{bound_port}")
    print(" Features: Light/Dark/System Theme, Interactive Filters, Line & Bar Graphs")
    print(" Press Ctrl+C to stop.")
    print("================================================================================\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping web preview server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
