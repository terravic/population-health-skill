#!/usr/bin/env python3
"""
Automated Verification Test Suite for Population Health Skill.
Verifies:
1. Data integrity & schema validation across all synthetic JSON files.
2. In-memory SQLite runtime view V_combined queries, fail-closed loading, and edge cases.
3. CUJ 1: Executive Dashboard & Geospatial Exploration (Surface 1 -> Surface 2 -> Surface 3).
4. CUJ 2: Actuarial Data Enrichment & HITL Staging (PQA -> PEA -> Surface 4 -> Commit).
5. A2UI v0.8 JSON schema compliance, pure ASCII output, and valid BasicCatalog components.
6. Regression tests for fact-checking, HTTP validation & path safety, Canvas XSS/filters,
   NL2SQL cohort parity, PQA/PEA behavior, map_generator fail-closed behavior, and OSS hygiene.
"""

import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stdout
from html.parser import HTMLParser
from unittest.mock import patch

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import generate_synthetic_data
import run_demo
import serve_web_preview
from engines.map_generator import (
    get_state_risk_data,
    render_regional_hotspots,
    render_us_risk_heatmap,
)
from engines.mock_database import MockDatabase
from engines.mock_nl2sql import MockNL2SQLEngine
from engines.mock_pea import MockPEAEngine
from engines.mock_pie import MockPIEEngine
from engines.mock_pqa import MockPQAEngine
from ui import generate_canvas_html
from ui.a2ui_catalog import make_button, make_divider, make_list_template
from ui.templates_cohort import get_cohort_comparison_surface
from ui.templates_dashboard import get_executive_dashboard_surface, render_dashboard_a2ui
from ui.templates_interventions import get_actionable_interventions_surface
from ui.vega_specs import (
    get_cohort_comparison_vega_spec,
    get_cost_vs_hcc_scatter_spec,
    get_us_choropleth_vega_spec,
)


class _ThemeSelectorParser(HTMLParser):
    """Parses #themeSelector and its icon-only <button> children from HTML."""

    def __init__(self):
        super().__init__()
        self.selector_attrs = None
        self.buttons = {}
        self._cur_btn = None
        self._svg_depth = 0

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        if attr_map.get("id") == "themeSelector":
            self.selector_attrs = attr_map
        if tag == "button" and attr_map.get("id") in ("themeBtnLight", "themeBtnDark", "themeBtnSystem"):
            self._cur_btn = {"attrs": attr_map, "has_svg": False, "visible_text": []}
            self.buttons[attr_map["id"]] = self._cur_btn
            return
        if self._cur_btn is not None and tag == "svg":
            self._cur_btn["has_svg"] = True
            self._svg_depth += 1

    def handle_endtag(self, tag):
        if self._cur_btn is None:
            return
        if tag == "svg" and self._svg_depth > 0:
            self._svg_depth -= 1
        elif tag == "button":
            self._cur_btn = None
            self._svg_depth = 0

    def handle_data(self, data):
        if self._cur_btn is not None and self._svg_depth == 0:
            self._cur_btn["visible_text"].append(data)


class TestPopulationHealthSkill(unittest.TestCase):
    """Full test suite covering database, engines, HTTP server, UI surfaces, and regressions."""

    @classmethod
    def setUpClass(cls):
        cls._template_db = MockDatabase()

    @classmethod
    def tearDownClass(cls):
        cls._template_db.close()

    def setUp(self):
        # Isolated per-test database clone prevents cross-test state pollution without reparsing JSON
        self.db = self._template_db.clone()
        self.pqa = MockPQAEngine()
        self.pea = MockPEAEngine(db=self.db, pqa=self.pqa)
        self.nl2sql = MockNL2SQLEngine(db=self.db)
        self.pie = MockPIEEngine(db=self.db)

    def tearDown(self):
        self.db.close()

    def test_01_synthetic_data_files_exist_and_valid(self):
        """Verify synthetic datasets exist and have expected record counts."""
        data_dir = os.path.join(BASE_DIR, "data")
        for fname in (
            "synthetic_members.json",
            "synthetic_geo_pdi.json",
            "synthetic_baseline_stats.json",
            "synthetic_proxies.json",
        ):
            self.assertTrue(os.path.isfile(os.path.join(data_dir, fname)))

        with open(os.path.join(data_dir, "synthetic_members.json"), encoding="utf-8") as f:
            members = json.load(f)
        self.assertEqual(len(members), 5000)

        with open(os.path.join(data_dir, "synthetic_baseline_stats.json"), encoding="utf-8") as f:
            baseline = json.load(f)
        self.assertGreaterEqual(len(baseline), 4)

    def test_02_database_view_and_baseline_stats(self):
        """Verify SQLite view V_combined serves correct records and baseline stats."""
        records, _, _ = self.db.execute_query("SELECT COUNT(*) AS total FROM V_combined;")
        self.assertEqual(records[0]["total"], 5000)

        sample, cols, _ = self.db.execute_query("SELECT * FROM V_combined LIMIT 1;")
        self.assertEqual(len(sample), 1)
        self.assertIn("member_id", cols)
        self.assertIn("composite_environmental_risk", cols)
        self.assertIn("hcc_inefficiency_score", cols)
        self.assertIn("air_quality_proxy", cols)

        baseline = self.db.get_baseline_stats_dict()
        self.assertEqual(baseline.get("total_cost"), 9080.0)
        self.assertEqual(baseline.get("hcc_score"), 1.10)
        self.assertEqual(baseline.get("copd_prevalence"), 0.082)
        self.assertEqual(baseline.get("composite_risk"), 0.42)

    def test_03_assets_generation(self):
        """Verify pre-rendered map and hotspot assets exist."""
        assets_dir = os.path.join(BASE_DIR, "assets")
        self.assertTrue(os.path.exists(os.path.join(assets_dir, "us_risk_heatmap.png")))
        self.assertTrue(os.path.exists(os.path.join(assets_dir, "regional_hotspots.png")))
        self.assertGreater(os.path.getsize(os.path.join(assets_dir, "us_risk_heatmap.png")), 10000)
        self.assertGreater(os.path.getsize(os.path.join(assets_dir, "regional_hotspots.png")), 10000)

    def test_04_cuj1_step1_executive_dashboard(self):
        """CUJ 1 Step 1: Render Executive Dashboard Surface with live 5,000-member metrics."""
        messages = get_executive_dashboard_surface()
        self.assertEqual(len(messages), 3)
        self.assertIn("beginRendering", messages[0])
        self.assertEqual(messages[0]["beginRendering"]["surfaceId"], "executive-dashboard")
        self.assertIn("surfaceUpdate", messages[1])

        components = messages[1]["surfaceUpdate"]["components"]
        comp_by_id = {c["id"]: c["component"] for c in components}
        self.assertIn("dash_root", comp_by_id)
        self.assertIn("kpi_card", comp_by_id)
        self.assertIn("map_image", comp_by_id)
        self.assertIn("btn_fl", comp_by_id)
        self.assertEqual(comp_by_id["kpi_lives_val"]["Text"]["text"]["literalString"], "5,000 Lives")

        payload_str = render_dashboard_a2ui()
        self.assertTrue(payload_str.startswith("<a2ui-json>"))
        self.assertTrue(payload_str.endswith("</a2ui-json>"))
        payload_str.encode("ascii")

    def test_05_cuj1_step2_florida_cohort_drilldown(self):
        """CUJ 1 Step 2: Resolve Florida Age 40-50 Cohort and Render Cohort Comparison Card."""
        cohort_res = self.nl2sql.resolve_cohort("Drilldown: Florida Hot Spot", state="FL", age_min=40, age_max=50)
        summary = cohort_res["summary"]

        self.assertGreater(summary["cohort_n"], 50)
        self.assertGreater(summary["median_cost"], summary["baseline_cost"])
        self.assertLess(summary["mean_hcc"], summary["baseline_hcc"])  # Paradox
        self.assertGreater(summary["composite_risk"], summary["baseline_risk"])

        messages = cohort_res["a2ui_messages"]
        self.assertEqual(messages[0]["beginRendering"]["surfaceId"], "cohort-comparison")

        comp_ids = [c["id"] for c in messages[1]["surfaceUpdate"]["components"]]
        self.assertIn("cohort_root", comp_ids)
        self.assertIn("tile_cost", comp_ids)
        self.assertIn("tile_hcc", comp_ids)
        self.assertIn("btn_gen_intervention", comp_ids)

    def test_06_cuj1_step3_actionable_interventions_and_factcheck(self):
        """CUJ 1 Step 3: Generate PIE Interventions, Run Fact Check & AutoRater."""
        summary = self.db.get_cohort_summary(state="FL", age_min=40, age_max=50)
        intv_res = self.pie.generate_interventions(cohort_summary=summary, state="FL", age_min=40, age_max=50)

        self.assertIn("Pricing", intv_res["pricing_intervention"]["persona"])
        self.assertIn("Clinical Operations", intv_res["clinical_intervention"]["persona"])
        self.assertEqual(intv_res["fact_checking"]["status"], "PASS")
        self.assertEqual(intv_res["fact_checking"]["match_rate"], "100%")
        self.assertEqual(intv_res["autorater"]["grounding"], 5.0)
        self.assertEqual(intv_res["autorater"]["clinical_safety"], 5.0)
        self.assertEqual(intv_res["autorater"]["tcpa_cms_compliance"], "PASS")

        messages = intv_res["a2ui_messages"]
        self.assertEqual(messages[0]["beginRendering"]["surfaceId"], "actionable-interventions")
        comp_ids = [c["id"] for c in messages[1]["surfaceUpdate"]["components"]]
        self.assertIn("pricing_intv_card", comp_ids)
        self.assertIn("clinical_intv_card", comp_ids)
        self.assertIn("factcheck_badge_card", comp_ids)
        self.assertIn("btn_dispatch", comp_ids)

    def test_07_cuj2_actuarial_enrichment_journey(self):
        """CUJ 2: Actuarial Proxy Quality Assessment & HITL Staging Approval (isolated DB)."""
        enrich_res = self.pea.run_enrichment_pipeline(
            "Help me find non-clinical ZIP-level drivers of cost not captured by HCC"
        )
        self.assertEqual(enrich_res["s1"]["status"], "PASS")
        self.assertEqual(enrich_res["s2"]["status"], "PASS")
        self.assertAlmostEqual(enrich_res["s2"]["proxies"][0]["correlation_r"], 0.33, places=2)
        self.assertAlmostEqual(enrich_res["s2"]["proxies"][1]["correlation_r"], 0.31, places=2)
        self.assertEqual(enrich_res["s3"]["status"], "READY_FOR_COMMIT")

        messages = enrich_res["a2ui_messages"]
        self.assertEqual(messages[0]["beginRendering"]["surfaceId"], "actuarial-hitl-approval")
        comp_ids = [c["id"] for c in messages[1]["surfaceUpdate"]["components"]]
        self.assertIn("proxy_eval_card", comp_ids)
        self.assertIn("quality_gates_card", comp_ids)
        self.assertIn("btn_approve", comp_ids)

        commit_res = self.pea.commit_approval(["PDI_AQI_PM25_Proxy", "Structural_Transit_Barrier_Proxy"])
        self.assertEqual(commit_res["status"], "COMMITTED")
        self.assertGreater(commit_res["committed_count"], 0)

    def test_08_vega_specs_validity_and_local_data(self):
        """Verify Vega-Lite specs embed local GeoJSON/data without broken URLs or external CDN."""
        us_spec = get_us_choropleth_vega_spec(db=self.db)
        self.assertIn("$schema", us_spec)
        self.assertEqual(us_spec["mark"]["type"], "geoshape")
        self.assertNotIn("url", us_spec["data"])
        self.assertIn("values", us_spec["data"])

        cohort_spec = get_cohort_comparison_vega_spec()
        self.assertIn("$schema", cohort_spec)
        self.assertEqual(cohort_spec["mark"]["type"], "bar")

        scatter_spec = get_cost_vs_hcc_scatter_spec(db=self.db, sample_size=50)
        self.assertNotIn("url", scatter_spec["data"])
        self.assertEqual(len(scatter_spec["data"]["values"]), 50)

    def test_09_canvas_html_generation_and_sync(self):
        """Verify Canvas HTML generator, MN filter, CSS badge fix, and checked-in artifact sync."""
        html = generate_canvas_html(db=self.db)
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("Population Health Intelligence", html)
        self.assertIn("cdn.jsdelivr.net/npm/chart.js", html)
        self.assertIn("cdn.tailwindcss.com", html)
        self.assertIn("data:image/png;base64,", html)
        self.assertIn("DATA_STORE", html)
        self.assertIn("Florida Coast (FL)", html)
        self.assertIn("Unpriced Risk Gap", html)
        self.assertIn('<option value="MN">Minnesota (MN)</option>', html)
        self.assertNotIn('<option value="WA">', html)
        self.assertNotIn(">50,000<", html)
        self.assertIn("rgba(22, 163, 74, 0.2)", html)

        match = re.search(r"const DATA_STORE = (\{.*?\});\n", html)
        self.assertIsNotNone(match, "DATA_STORE JSON block not found in Canvas HTML")
        data_store = json.loads(match.group(1))
        self.assertEqual(data_store["total_lives"], 5000)
        self.assertEqual(len(data_store["members"]["rows"]), 5000)
        self.assertIn("MN", data_store["members"]["states"])
        self.assertEqual(len(data_store["members"]["states"]), 15)
        self.assertIn("MN", data_store["monthly_trends_by_state"])

        canvas_path = os.path.join(BASE_DIR, "ui", "population_health_canvas.html")
        with open(canvas_path, encoding="utf-8") as f:
            checked_in = f.read()
        self.assertEqual(html, checked_in, "ui/population_health_canvas.html is out of sync with generate_canvas_html()")

    # --- Regression tests for all code-review findings ---

    def test_10_pie_verify_facts_and_zero_boundaries(self):
        """Verify verify_facts fails on fabricated claims and generate_interventions handles 0 loading / empty cohort."""
        fl_summary = self.db.get_cohort_summary(state="FL", age_min=40, age_max=50)
        bogus = self.pie.verify_facts(
            {"median_cost": 999999.0, "baseline_cost": -500.0, "cohort_n": 123456, "unpriced_loading": 1.0},
            fl_summary,
        )
        self.assertEqual(bogus["status"], "FAIL")
        self.assertEqual(bogus["verified_count"], 0)
        self.assertEqual(bogus["match_rate"], "0.0%")
        self.assertTrue(all(not d["verified"] for d in bogus["details"]))

        empty_claims = self.pie.verify_facts({}, fl_summary)
        self.assertEqual(empty_claims["status"], "FAIL")

        bool_claims = self.pie.verify_facts({"cohort_n": True}, {"cohort_n": 1})
        self.assertEqual(bool_claims["status"], "FAIL")

        empty_vt = self.db.get_cohort_summary(state="VT", age_min=95, age_max=99)
        self.assertEqual(empty_vt["cohort_n"], 0)
        intv_vt = self.pie.generate_interventions(
            cohort_summary=empty_vt, state="VT", age_min=95, age_max=99, target_loading=0.0
        )
        self.assertEqual(intv_vt["pricing_intervention"]["margin_protection"], "$0.00M")
        self.assertIn("+$0/member/year", intv_vt["pricing_intervention"]["primary_action"])
        self.assertTrue(all(z.startswith("05") for z in intv_vt["pricing_intervention"]["target_zips"]))
        self.assertEqual(intv_vt["cohort_id"], "VT_95_99")

    def test_11_nl2sql_cohort_parity_all_states_and_case_handling(self):
        """Verify NL2SQL filter parity, all 15 states, 'Oh,' collision fix, lowercase state, and real ZIPs."""
        res = self.nl2sql.resolve_cohort("COPD patients in high pollution areas in Florida age 40 to 50")
        self.assertEqual(res["total_records_matched"], res["summary"]["cohort_n"])
        self.assertGreater(res["summary"]["cohort_n"], 0)
        self.assertLess(res["summary"]["cohort_n"], 365)

        for code in ("PA", "IL", "NH", "MN", "CO"):
            parsed = self.nl2sql.parse_intent_to_cohort_params(f"Show me {code} members")
            self.assertEqual(parsed["state"], code)

        vt_parsed = self.nl2sql.parse_intent_to_cohort_params("Oh, show me Vermont members")
        self.assertEqual(vt_parsed["state"], "VT")

        oh_parsed = self.nl2sql.parse_intent_to_cohort_params("Show me OH members")
        self.assertEqual(oh_parsed["state"], "OH")

        fl_lower = self.nl2sql.resolve_cohort(state="fl", age_min=40, age_max=50)
        self.assertGreater(fl_lower["total_records_matched"], 0)
        self.assertEqual(fl_lower["summary"]["state"], "FL")

        vt_res = self.nl2sql.resolve_cohort("Vermont members")
        self.assertEqual(vt_res["summary"]["state"], "VT")
        self.assertNotIn("77012", vt_res["a2ui_payload"])
        self.assertNotIn("Age None", vt_res["a2ui_payload"])

    def test_12_database_fail_closed_zero_baselines_and_null_join(self):
        """Verify missing files raise FileNotFoundError, zero baselines avoid ZeroDivisionError, NULL join handled."""
        with tempfile.TemporaryDirectory() as empty_dir:
            with self.assertRaises(FileNotFoundError):
                MockDatabase(data_dir=empty_dir)

        # Zero baseline denominators must not crash
        with self.db._lock:
            self.db.conn.execute("UPDATE baseline_stats SET population_value = 0.0;")
            self.db.conn.commit()
        summary_zero = self.db.get_cohort_summary(state="FL", age_min=40, age_max=50)
        self.assertEqual(summary_zero["cost_delta_pct"], 0.0)
        self.assertEqual(summary_zero["hcc_delta_pct"], 0.0)

        # Surface 2 template also guards zero baseline denominators
        msgs = get_cohort_comparison_surface(
            baseline_cost=0.0, baseline_hcc=0.0, baseline_copd=0.0, baseline_risk=0.0
        )
        self.assertEqual(len(msgs), 3)

        # Member whose ZIP is absent from geo_pdi yields NULL LEFT JOIN columns; must not raise TypeError
        with self.db._lock:
            self.db.conn.execute(
                "INSERT INTO members VALUES ('MBR-ORPHAN', 45, 'F', 'ZZ', '99', '00000', '[\"none\"]', 1.0, 5000.0);"
            )
            self.db.conn.commit()
        aggs = self.db.get_state_aggregates()
        zz = next(r for r in aggs if r["state"] == "ZZ")
        self.assertEqual(zz["mean_risk"], 0.0)
        self.assertEqual(zz["mean_aqi"], 0.0)

        # Empty cohort preserves schema keys
        empty = self.db.get_cohort_summary(state="FL", age_min=95, age_max=99)
        for key in ("state", "age_min", "age_max", "cohort_n", "top_zips", "values_array"):
            self.assertIn(key, empty)
        self.assertEqual(empty["state"], "FL")

    def test_13_pea_commit_approval_and_pqa_heat_routing(self):
        """Verify PEA respects proxy_names (NOOP on empty, rejects unknown, selective update) & PQA heat routing."""
        before, _, _ = self.db.execute_query("SELECT * FROM proxies WHERE zip = '33010';")
        noop = self.pea.commit_approval([])
        self.assertEqual(noop["status"], "NOOP")
        self.assertEqual(noop["committed_count"], 0)
        after_noop, _, _ = self.db.execute_query("SELECT * FROM proxies WHERE zip = '33010';")
        self.assertEqual(before, after_noop)

        with self.assertRaises(ValueError):
            self.pea.commit_approval(["Nonexistent_Proxy"])

        orig_struct = before[0]["structural_barrier_risk"]
        res_single = self.pea.commit_approval(["PDI_AQI_PM25_Proxy"])
        self.assertEqual(res_single["status"], "COMMITTED")
        after_single, _, _ = self.db.execute_query("SELECT * FROM proxies WHERE zip = '33010';")
        self.assertAlmostEqual(after_single[0]["air_quality_proxy"], 0.94, places=2)
        self.assertEqual(after_single[0]["structural_barrier_risk"], orig_struct)

        heat_intake = self.pqa.process_intake("Evaluate urban heat wave cardiovascular mortality drivers")
        heat_names = [c["name"] for c in heat_intake["candidates"]]
        self.assertIn("Urban_Heat_Island_Vulnerability_Proxy", heat_names)

    def test_14_a2ui_bool_before_int_and_dynamic_non_fl_surfaces(self):
        """Verify make_button emits literalBoolean for bools and CA surfaces do not leak FL metrics."""
        btn = make_button("b", "t", "act", {"flag": True, "count": 3, "items": ["a", "b"]})
        ctx = {entry["key"]: entry["value"] for entry in btn["component"]["Button"]["action"]["context"]}
        self.assertEqual(ctx["flag"], {"literalBoolean": True})
        self.assertEqual(ctx["count"], {"literalNumber": 3})
        self.assertEqual(ctx["items"], {"literalString": '["a", "b"]'})

        ca_res = self.nl2sql.resolve_cohort("California members age 40 to 50", state="CA", age_min=40, age_max=50)
        self.assertNotIn("53.1%", ca_res["a2ui_payload"])
        self.assertNotIn("15.5%", ca_res["a2ui_payload"])

        ca_intv = self.pie.generate_interventions(
            cohort_summary=ca_res["summary"], state="CA", age_min=40, age_max=50
        )
        self.assertNotIn("FL_40_50", ca_intv["a2ui_payload"])
        self.assertNotIn("33010", ca_intv["a2ui_payload"])
        self.assertNotIn("53.1%", ca_intv["a2ui_payload"])

    def test_15_canvas_xss_escaping(self):
        """Verify script breakout payload in DB cannot escape inline DATA_STORE <script> block."""
        xss_payload = "</script><script>alert(1)</script>"
        with self.db._lock:
            self.db.conn.execute("UPDATE members SET zip = ? WHERE member_id = 'MBR-00001';", (xss_payload,))
            self.db.conn.commit()
        html = generate_canvas_html(db=self.db)
        self.assertNotIn(xss_payload, html)
        self.assertIn("\\u003c/script\\u003e\\u003cscript\\u003ealert(1)\\u003c/script\\u003e", html)

    def test_16_http_server_validation_path_safety_and_endpoints(self):
        """Verify live HTTP boundary validation, asset directory safety, HEAD block, and POST endpoints."""
        server = serve_web_preview.ReusableThreadingHTTPServer(
            ("127.0.0.1", 0), serve_web_preview.PopulationHealthPreviewHandler
        )
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{port}"

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def request(path: str, method: str = "GET", body: bytes = None):
            headers = {"Content-Type": "application/json"} if body is not None else {}
            req = urllib.request.Request(base_url + path, data=body, headers=headers, method=method)
            try:
                with opener.open(req, timeout=5) as resp:
                    return resp.status, dict(resp.headers), resp.read()
            except urllib.error.HTTPError as err:
                return err.code, dict(err.headers), err.read()

        with patch.object(serve_web_preview, "get_database", return_value=self.db), \
             patch.object(serve_web_preview, "get_pie_engine", return_value=self.pie), \
             patch.object(serve_web_preview, "get_pea_engine", return_value=self.pea):
            try:
                # 1. Invalid age_min returns 400 JSON instead of dropping socket
                code, _, raw = request("/api/filter_cohort?state=FL&age_min=abc&age_max=50")
                self.assertEqual(code, 400)
                self.assertIn("error", json.loads(raw))

                code, _, _ = request("/api/filter_cohort?state=FL&age_min=60&age_max=40")
                self.assertEqual(code, 400)

                code, _, _ = request("/api/filter_cohort?state=FL&age_min=40&age_max=50&risk_tier=bogus")
                self.assertEqual(code, 400)

                # 2. high_pm25 filters aqi_pm25 > 100 and lowercase state works
                code, _, raw = request("/api/filter_cohort?state=fl&age_min=40&age_max=50&risk_tier=high_pm25")
                self.assertEqual(code, 200)
                summary = json.loads(raw)["summary"]
                expected_n = self.db.execute_query(
                    "SELECT COUNT(*) AS c FROM V_combined WHERE state = 'FL' AND age BETWEEN 40 AND 50 AND aqi_pm25 > 100;"
                )[0][0]["c"]
                self.assertEqual(summary["cohort_n"], expected_n)

                # 3. Asset directory & path traversal return 404; valid PNG returns 200
                code, _, _ = request("/assets/")
                self.assertEqual(code, 404)
                code, _, _ = request("/assets/../SKILL.md")
                self.assertEqual(code, 404)
                code, hdrs, png_bytes = request("/assets/us_risk_heatmap.png")
                self.assertEqual(code, 200)
                self.assertEqual(hdrs.get("Content-Type"), "image/png")
                self.assertTrue(png_bytes.startswith(b"\x89PNG"))

                # 4. HEAD blocked with 405 (no repo file disclosure)
                code, _, _ = request("/.git/config", method="HEAD")
                self.assertEqual(code, 405)
                code, _, _ = request("/SKILL.md", method="HEAD")
                self.assertEqual(code, 405)

                # 5. Unknown surface & chart type return 404/400
                code, _, _ = request("/api/surface?name=does_not_exist")
                self.assertEqual(code, 404)
                code, _, _ = request("/api/chart_data?type=unknown")
                self.assertEqual(code, 400)

                # 6. Dynamic CA cohort & interventions do not leak hardcoded FL figures
                code, _, raw = request("/api/surface?name=cohort_ca")
                self.assertEqual(code, 200)
                ca_html = json.loads(raw)["html"]
                self.assertNotIn("53.1%", ca_html)
                self.assertNotIn("15.5%", ca_html)

                code, _, raw = request("/api/surface?name=interventions&state=CA")
                self.assertEqual(code, 200)
                ca_intv_html = json.loads(raw)["html"]
                self.assertIn("CA Cohort", ca_intv_html)
                self.assertNotIn("Florida High-Risk Corridor", ca_intv_html)

                # 6b. Interventions onclick attribute resists JS string breakout via state query param
                injected_state = "FL',0,0);([]+[])[0]//"
                encoded_state = urllib.parse.quote(injected_state, safe="")
                code, _, raw = request(f"/api/surface?name=interventions&state={encoded_state}")
                self.assertEqual(code, 200)
                injected_html = json.loads(raw)["html"]
                onclick_values = []

                class _BtnParser(HTMLParser):
                    def handle_starttag(self, tag, attrs):
                        attr_map = dict(attrs)
                        if attr_map.get("id") == "btn-dispatch-outreach":
                            onclick_values.append(attr_map.get("onclick", ""))

                _BtnParser().feed(injected_html)
                self.assertEqual(len(onclick_values), 1)
                self.assertEqual(
                    onclick_values[0],
                    f"dispatchOutreach({json.dumps(injected_state.upper())}, 40, 50)",
                )

                # 7. POST /api/commit_proxies and /api/dispatch_outreach
                code, _, raw = request("/api/commit_proxies", method="POST", body=json.dumps({"proxies": []}).encode())
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(raw)["status"], "NOOP")

                code, _, _ = request("/api/commit_proxies", method="POST", body=json.dumps({"proxies": ["Bad"]}).encode())
                self.assertEqual(code, 400)

                code, _, raw = request(
                    "/api/commit_proxies",
                    method="POST",
                    body=json.dumps({"proxies": ["PDI_AQI_PM25_Proxy"]}).encode(),
                )
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(raw)["status"], "COMMITTED")

                code, _, raw = request(
                    "/api/dispatch_outreach",
                    method="POST",
                    body=json.dumps({"state": "FL", "age_min": 40, "age_max": 50}).encode(),
                )
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(raw)["status"], "DISPATCHED")

                code, _, _ = request(
                    "/api/dispatch_outreach",
                    method="POST",
                    body=json.dumps({"state": "FL", "age_min": True, "age_max": 50}).encode(),
                )
                self.assertEqual(code, 400)

                # 8. Strict POST validation: reject float age, non-RFC JSON Infinity/NaN, non-string state; preserve ALL
                code, _, _ = request(
                    "/api/dispatch_outreach",
                    method="POST",
                    body=json.dumps({"state": "FL", "age_min": 40.5, "age_max": 50}).encode(),
                )
                self.assertEqual(code, 400)

                code, _, _ = request(
                    "/api/dispatch_outreach",
                    method="POST",
                    body=b'{"state": "FL", "age_min": Infinity, "age_max": 50}',
                )
                self.assertEqual(code, 400)

                code, _, _ = request(
                    "/api/dispatch_outreach",
                    method="POST",
                    body=json.dumps({"state": 123, "age_min": 40, "age_max": 50}).encode(),
                )
                self.assertEqual(code, 400)

                code, _, raw = request(
                    "/api/dispatch_outreach",
                    method="POST",
                    body=json.dumps({"state": "ALL", "age_min": 40, "age_max": 50}).encode(),
                )
                self.assertEqual(code, 200)
                all_outreach = json.loads(raw)
                self.assertEqual(all_outreach["state"], "ALL")
                self.assertEqual(
                    all_outreach["cohort_n"],
                    self.db.get_cohort_count(state="ALL", age_min=40, age_max=50),
                )

                code, _, raw = request("/api/surface?name=interventions&state=ALL")
                self.assertEqual(code, 200)
                self.assertIn("ALL Cohort", json.loads(raw)["html"])

                code, _, raw = request("/api/chart_data?type=longitudinal_trend&state=ALL")
                self.assertEqual(code, 200)
                all_trend = json.loads(raw)
                self.assertEqual(all_trend["cohort_claims_cost"], all_trend["baseline_claims_cost"])

                code, _, _ = request("/assets/" + ("a" * 400) + ".png")
                self.assertEqual(code, 404)

                code, _, raw = request("/api/surface?name=analytics")
                self.assertEqual(code, 200)
                analytics_html = json.loads(raw)["html"]
                for fid in ("filter-state", "filter-age", "filter-condition", "filter-risk"):
                    self.assertIn(f'for="{fid}"', analytics_html)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_17_map_generator_corrupt_json_fails_closed(self):
        """Verify corrupt synthetic_geo_pdi.json raises JSONDecodeError instead of silently falling back."""
        with tempfile.TemporaryDirectory() as tmp_dir:
            with open(os.path.join(tmp_dir, "synthetic_geo_pdi.json"), "w", encoding="utf-8") as f:
                f.write("{corrupt json")
            with self.assertRaises(json.JSONDecodeError):
                get_state_risk_data(data_dir=tmp_dir)

    def test_18_plugin_version_and_ascii_cli_demo(self):
        """Verify plugin.json version is 2.0.0 and run_demo output is cp1252/ASCII safe."""
        with open(os.path.join(BASE_DIR, "plugin.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        self.assertEqual(manifest["version"], "2.0.0")

        buf = io.StringIO()
        with patch.object(run_demo, "get_nl2sql_engine", return_value=self.nl2sql), \
             patch.object(run_demo, "get_pie_engine", return_value=self.pie), \
             patch.object(run_demo, "get_pea_engine", return_value=self.pea), \
             redirect_stdout(buf):
            run_demo.run_cuj_1()
            run_demo.run_cuj_2()
        output = buf.getvalue()
        output.encode("cp1252")  # Must encode cleanly on Windows default console encoding
        self.assertIn("CUJ 1:", output)
        self.assertIn("CUJ 2:", output)

    def test_19_oss_hygiene_no_internal_codenames(self):
        """Verify no internal Google codenames appear in public tracked text files."""
        forbidden = re.compile(
            "|".join([
                "jet" + "ski",
                "anti" + "gravity",
                r"\bspa" + r"rk\b",
                r"\bge\s+" + r"app\b",
                "gemini enterprise " + "app",
                "goo" + "gle3",
                r"\bci" + r"tc\b",
            ]),
            re.IGNORECASE,
        )
        tracked = subprocess.check_output(
            ["git", "-C", BASE_DIR, "ls-files"], text=True, encoding="utf-8"
        ).splitlines()
        offenders = []
        for rel in tracked:
            if rel.endswith((".png", ".jpg", ".jpeg", ".gif", ".ico")):
                continue
            full = os.path.join(BASE_DIR, rel)
            with open(full, encoding="utf-8") as f:
                for lineno, line in enumerate(f, 1):
                    if "data:image/png;base64," in line:
                        continue
                    match = forbidden.search(line)
                    if match:
                        offenders.append(f"{rel}:{lineno}: {match.group(0)}")
        self.assertEqual(offenders, [], f"Internal codename(s) found: {offenders}")

    def test_20_icon_only_three_way_theme_selector(self):
        """Verify Canvas HTML and Web Preview both expose an icon-only Light/Dark/System selector."""
        canvas_html = generate_canvas_html(db=self.db)
        for label, doc in (
            ("canvas", canvas_html),
            ("web_preview", serve_web_preview.HTML_TEMPLATE),
        ):
            with self.subTest(dashboard=label):
                self.assertNotIn("toggleTheme(", doc)
                self.assertNotIn('id="theme-icon"', doc)
                self.assertNotIn('id="theme-label"', doc)
                self.assertNotIn('id="theme-toggle-btn"', doc)
                self.assertIn("prefers-color-scheme: dark", doc)
                self.assertIn("addEventListener('change'", doc)
                self.assertIn("localStorage.getItem('ph-theme')", doc)

                parser = _ThemeSelectorParser()
                parser.feed(doc)
                self.assertIsNotNone(parser.selector_attrs, f"#themeSelector not found in {label}")
                self.assertEqual(parser.selector_attrs.get("role"), "group")
                self.assertEqual(parser.selector_attrs.get("aria-label"), "Color theme")

                for btn_id, mode in (
                    ("themeBtnLight", "light"),
                    ("themeBtnDark", "dark"),
                    ("themeBtnSystem", "system"),
                ):
                    self.assertIn(btn_id, parser.buttons, f"{btn_id} button not found in {label}")
                    btn = parser.buttons[btn_id]
                    attrs = btn["attrs"]
                    self.assertEqual(attrs.get("data-theme"), mode)
                    self.assertEqual(attrs.get("aria-pressed"), "false")
                    self.assertTrue(attrs.get("aria-label"))
                    self.assertTrue(attrs.get("title"))
                    self.assertNotIn("onclick", attrs)
                    self.assertTrue(btn["has_svg"], f"{btn_id} missing inline <svg> in {label}")
                    visible_text = "".join(btn["visible_text"]).strip()
                    self.assertEqual(visible_text, "", f"Unexpected visible text in {btn_id}: {visible_text!r}")

    def test_21_p1_p2_parity_boundaries_and_accessibility_regressions(self):
        """Regression tests for ALL trends, NL2SQL fallback/hyphen, PIE bounds/grounding, BOM/LIKE, single-proxy HITL, and a11y."""
        from ui.a2ui_catalog import format_a2ui_payload

        # 1. ALL longitudinal trend uses national baseline ($9,080/yr), not Florida hotspot curve
        all_trend = self.db.get_longitudinal_monthly_trends("ALL")
        fl_trend = self.db.get_longitudinal_monthly_trends("FL")
        self.assertEqual(sum(all_trend["cohort_claims_cost"]), 9080)
        self.assertNotEqual(all_trend["cohort_claims_cost"], fl_trend["cohort_claims_cost"])

        # 2. NL2SQL does not leak FL 40-50 fallback into condition/explicit-state queries or match "co-pay"
        copd_all = self.nl2sql.parse_intent_to_cohort_params("Show me COPD patients")
        self.assertIsNone(copd_all["state"])
        self.assertIsNone(copd_all["age_min"])
        self.assertEqual(copd_all["condition"], "copd")

        ca_all = self.nl2sql.resolve_cohort("Show me all members", state="CA")
        self.assertEqual(ca_all["query_parsed"]["state"], "CA")
        self.assertIsNone(ca_all["query_parsed"]["age_min"])
        self.assertIsNone(ca_all["query_parsed"]["age_max"])

        copay = self.nl2sql.parse_intent_to_cohort_params("Show high costs for co-pay members")
        self.assertNotEqual(copay["state"], "CO")

        # 3. PIE inherits summary age bounds, fails closed on invalid target_loading, syncs Grounding on FAIL
        ca_summary = self.db.get_cohort_summary(state="CA", age_min=None, age_max=None)
        ca_intv = self.pie.generate_interventions(cohort_summary=ca_summary)
        self.assertEqual(ca_intv["cohort_id"], "CA_ALL")
        self.assertEqual(ca_intv["age_range"], "ALL")

        for bad_loading in (-100.0, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                self.pie.generate_interventions(cohort_summary=ca_summary, target_loading=bad_loading)

        mismatch = self.pie.generate_interventions(cohort_summary=ca_summary, target_loading=9999.0)
        self.assertEqual(mismatch["fact_checking"]["status"], "FAIL")
        self.assertEqual(mismatch["autorater"]["grounding"], 2.0)
        comp_by_id = {
            c["id"]: c["component"] for c in mismatch["a2ui_messages"][1]["surfaceUpdate"]["components"]
        }
        self.assertEqual(comp_by_id["ar_s1_val"]["Text"]["text"]["literalString"], "2.0 / 5.0")

        # 4. SQL LIKE wildcards in condition are escaped (cannot match '["none"]' rows)
        wildcard_summary = self.db.get_cohort_summary(state="FL", age_min=40, age_max=50, condition="%")
        self.assertEqual(wildcard_summary["cohort_n"], 0)

        # 5. UTF-8 BOM datasets load cleanly; non-list JSON fails closed with ValueError
        with tempfile.TemporaryDirectory() as tmp_dir:
            with open(os.path.join(tmp_dir, "synthetic_geo_pdi.json"), "w", encoding="utf-8-sig") as f:
                json.dump([{"state": "FL", "composite_environmental_risk": 0.9}], f)
            self.assertAlmostEqual(get_state_risk_data(data_dir=tmp_dir)["FL"], 0.9)

            with open(os.path.join(tmp_dir, "synthetic_geo_pdi.json"), "w", encoding="utf-8") as f:
                f.write("{}")
            with self.assertRaises(ValueError):
                get_state_risk_data(data_dir=tmp_dir)

        # 6. Single-candidate PEA enrichment does not duplicate proxy_1 as proxy_2; PQA recognizes "PM2.5"
        heat_enrich = self.pea.run_enrichment_pipeline("Evaluate urban heat wave cardiovascular mortality drivers")
        heat_comp_ids = {c["id"] for c in heat_enrich["a2ui_messages"][1]["surfaceUpdate"]["components"]}
        self.assertNotIn("proxy_row_2", heat_comp_ids)
        approve_btn = next(
            c for c in heat_enrich["a2ui_messages"][1]["surfaceUpdate"]["components"] if c["id"] == "btn_approve"
        )
        proxies_ctx = next(
            e["value"]["literalString"]
            for e in approve_btn["component"]["Button"]["action"]["context"]
            if e["key"] == "proxies"
        )
        self.assertEqual(json.loads(proxies_ctx), ["Urban_Heat_Island_Vulnerability_Proxy"])

        pm_intake = self.pqa.process_intake("Evaluate PM2.5 mortality drivers")
        self.assertIn("PDI_AQI_PM25_Proxy", [c["name"] for c in pm_intake["candidates"]])

        # 7. format_a2ui_payload rejects NaN; dashboard hotspot_1 syncs unpriced_gap
        with self.assertRaises(ValueError):
            format_a2ui_payload([{"val": float("nan")}])
        dash_msgs = get_executive_dashboard_surface(unpriced_gap="+$4,500/mbr")
        dash_by_id = {c["id"]: c["component"] for c in dash_msgs[1]["surfaceUpdate"]["components"]}
        self.assertIn("+$4,500/mbr", dash_by_id["hotspot_1"]["Text"]["text"]["literalString"])

        # 8. Canvas accessibility & offline CDN guards; Web Preview updates ageGradientChart & resets filter-risk
        canvas_html = generate_canvas_html(db=self.db)
        self.assertNotIn('<div onclick="drilldownCohort(', canvas_html)
        self.assertIn('<button type="button" onclick="drilldownCohort(\'FL\', 40, 50)"', canvas_html)
        for fid in ("filter-state", "filter-age", "filter-condition", "filter-risk"):
            self.assertIn(f'for="{fid}"', canvas_html)
        self.assertIn("typeof tailwind !== 'undefined'", canvas_html)
        self.assertIn("typeof Chart === 'undefined'", canvas_html)
        self.assertIn("updateStateCharts(state)", serve_web_preview.HTML_TEMPLATE)
        self.assertIn("setFieldValue('filter-risk'", serve_web_preview.HTML_TEMPLATE)

    def test_22_database_cohort_records_lifecycle_security_and_compat(self):
        """Verify tuple/Row/dict cohort summary parity, order_by allowlist, DB lifecycle, avg_cost, and compact members."""
        # 1. summarize_cohort_records() parity across tuple, sqlite3.Row, and dict inputs
        sql, params = self.db.build_cohort_query(state="FL", age_min=40, age_max=50, order_by="total_cost DESC")
        tuple_rows = self.db.fetch_tuples(sql, tuple(params))
        sqlite_rows, cols = self.db.fetch_rows(sql, tuple(params))
        dict_rows = [dict(zip(cols, r)) for r in sqlite_rows]

        sum_tuple = self.db.summarize_cohort_records(tuple_rows, None, "FL", 40, 50)
        sum_row = self.db.summarize_cohort_records(sqlite_rows, None, "FL", 40, 50)
        sum_dict = self.db.summarize_cohort_records(dict_rows, None, "FL", 40, 50)
        self.assertEqual(sum_tuple, sum_row)
        self.assertEqual(sum_tuple, sum_dict)

        # Wrong-width tuple input (e.g. SELECT * FROM V_combined) must fail closed
        star_tuples = self.db.fetch_tuples("SELECT * FROM V_combined LIMIT 3;")
        with self.assertRaises(ValueError):
            self.db.summarize_cohort_records(star_tuples, None, "FL", 40, 50)

        # 2. build_cohort_query() order_by allowlist accepts valid clauses and rejects SQL injection
        sql_asc, _ = self.db.build_cohort_query(state="FL", order_by="age")
        self.assertIn("ORDER BY age ASC", sql_asc)
        sql_mixed, _ = self.db.build_cohort_query(state="FL", order_by="hcc_score desc")
        self.assertIn("ORDER BY hcc_score DESC", sql_mixed)
        for bad_order in (
            "total_cost DESC; DROP TABLE members",
            "total_cost DESC UNION SELECT 1",
            "unknown_col ASC",
            "age SIDEWAYS",
            "",
            "   ",
            123,
        ):
            with self.assertRaises(ValueError, msg=f"order_by={bad_order!r} should be rejected"):
                self.db.build_cohort_query(state="FL", order_by=bad_order)

        # 3. get_state_aggregates() retains avg_cost (float or None) and get_compact_members() matches snapshot
        aggs = self.db.get_state_aggregates()
        fl_agg = next(r for r in aggs if r["state"] == "FL")
        self.assertIn("avg_cost", fl_agg)
        self.assertIsInstance(fl_agg["avg_cost"], float)
        self.assertGreater(fl_agg["avg_cost"], 0.0)

        with self.db._lock:
            self.db.conn.execute(
                "INSERT INTO members VALUES ('MBR-NULLCOST', 45, 'F', 'QQ', '98', '00001', '[\"none\"]', 1.0, NULL);"
            )
            self.db.conn.commit()
        qq_agg = next(r for r in self.db.get_state_aggregates() if r["state"] == "QQ")
        self.assertIsNone(qq_agg["avg_cost"])

        self.assertEqual(self.db.get_compact_members(), self.db.get_canvas_snapshot()["compact_members"])

        # 4. Context manager lifecycle and clone() cleanup on backup failure
        with MockDatabase() as managed_db:
            self.assertEqual(managed_db.get_cohort_count(), 5000)
        with self.assertRaises(sqlite3.ProgrammingError):
            managed_db.get_cohort_count()

        created_conns = []
        real_connect = sqlite3.connect

        def _tracking_connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            created_conns.append(conn)
            return conn

        with patch("engines.mock_database.sqlite3.connect", side_effect=_tracking_connect):
            with self.assertRaises(sqlite3.ProgrammingError):
                managed_db.clone()
        self.assertEqual(len(created_conns), 1)
        with self.assertRaises(sqlite3.ProgrammingError):
            created_conns[0].execute("SELECT 1;")

    def test_23_map_rendering_smoke_and_api_compatibility(self):
        """Verify map rendering paths, A2UI catalog builders, one-sided age bounds, and synthetic data signatures."""
        # 1. Smoke test refactored map rendering functions into a temporary directory
        with tempfile.TemporaryDirectory() as tmp_dir:
            heatmap_path = os.path.join(tmp_dir, "heatmap.png")
            hotspots_path = os.path.join(tmp_dir, "hotspots.png")
            with redirect_stdout(io.StringIO()):
                out_heat = render_us_risk_heatmap(output_path=heatmap_path)
                out_hot = render_regional_hotspots(output_path=hotspots_path)
            self.assertEqual(out_heat, heatmap_path)
            self.assertEqual(out_hot, hotspots_path)
            for path in (heatmap_path, hotspots_path):
                self.assertTrue(os.path.isfile(path))
                self.assertGreater(os.path.getsize(path), 10000)
                with open(path, "rb") as f:
                    self.assertEqual(f.read(4), b"\x89PNG")

        # 2. Restored A2UI BasicCatalog builders make_divider() and make_list_template()
        divider = make_divider("div_1")
        self.assertEqual(divider, {"id": "div_1", "component": {"Divider": {}}})
        lst = make_list_template("list_1", "item_tpl", "/rows")
        self.assertEqual(
            lst,
            {
                "id": "list_1",
                "component": {
                    "List": {
                        "children": {
                            "template": {
                                "componentId": "item_tpl",
                                "dataBinding": "/rows",
                            }
                        }
                    }
                },
            },
        )

        # 3. Consistent cohort_id for one-sided age bounds across Surface 2, Surface 3, and PIE
        for age_min, age_max, expected_id in (
            (40, None, "FL_40_plus"),
            (None, 50, "FL_upto_50"),
        ):
            s2 = get_cohort_comparison_surface(state="FL", age_min=age_min, age_max=age_max)
            s2_btn = next(c for c in s2[1]["surfaceUpdate"]["components"] if c["id"] == "btn_gen_intervention")
            s2_ctx = {e["key"]: e["value"] for e in s2_btn["component"]["Button"]["action"]["context"]}
            self.assertEqual(s2_ctx["cohort_id"], {"literalString": expected_id})

            s3 = get_actionable_interventions_surface(state="FL", age_min=age_min, age_max=age_max)
            s3_btn = next(c for c in s3[1]["surfaceUpdate"]["components"] if c["id"] == "btn_dispatch")
            s3_ctx = {e["key"]: e["value"] for e in s3_btn["component"]["Button"]["action"]["context"]}
            self.assertEqual(s3_ctx["cohort_id"], {"literalString": expected_id})

            pie_res = self.pie.generate_interventions(state="FL", age_min=age_min, age_max=age_max)
            self.assertEqual(pie_res["cohort_id"], expected_id)

        # 4. Backwards-compatible generate_synthetic_data signatures (positional & keyword)
        members_pos = generate_synthetic_data.generate_members_data([], 5)
        members_kw = generate_synthetic_data.generate_members_data(geo_pdi_list=[], num_members=5)
        self.assertEqual(len(members_pos), 5)
        self.assertEqual(len(members_kw), 5)
        baseline_pos = generate_synthetic_data.generate_baseline_stats([], [])
        baseline_kw = generate_synthetic_data.generate_baseline_stats(members=[], geo_pdi_list=[])
        self.assertEqual(baseline_pos, baseline_kw)
        self.assertGreaterEqual(len(baseline_pos), 4)


if __name__ == "__main__":
    unittest.main(verbosity=2)
