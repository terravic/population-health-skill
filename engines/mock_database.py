"""
Mock In-Memory Database Engine for Population Health Skill.
Loads synthetic JSON datasets into an in-memory SQLite database and serves
the runtime view V_combined with zero cloud dependencies.
"""

import json
import os
import sqlite3
import threading
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")


def _pct_delta(value: float, baseline: float) -> float:
    """Computes percentage change relative to baseline, returning 0.0 if baseline is zero."""
    if not baseline:
        return 0.0
    return round(((value - baseline) / baseline) * 100, 1)


def _normalize_state(state: Optional[str]) -> Optional[str]:
    """Normalizes state codes to uppercase, treating blank or 'ALL' as unfiltered."""
    if not isinstance(state, str):
        return None
    cleaned = state.strip().upper()
    if not cleaned or cleaned == "ALL":
        return None
    return cleaned


class MockDatabase:
    """In-memory SQLite database managing Population Health member, geospatial, baseline, and proxy data."""

    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or DATA_DIR
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        try:
            with self._lock:
                self._init_schema()
                self._load_datasets()
                self._create_views()
        except Exception:
            self.conn.close()
            raise

    def _init_schema(self):
        """Initializes relational tables for members, geo context, proxies, and baseline."""
        cur = self.conn.cursor()
        
        cur.execute("""
            CREATE TABLE members (
                member_id TEXT PRIMARY KEY,
                age INTEGER,
                gender TEXT,
                state TEXT,
                state_fips TEXT,
                zip TEXT,
                chronic_conditions TEXT,
                hcc_score REAL,
                total_cost REAL
            );
        """)

        cur.execute("""
            CREATE TABLE geo_pdi (
                state TEXT,
                state_fips TEXT,
                zip TEXT PRIMARY KEY,
                pdi_embedding TEXT,
                aqi_pm25 REAL,
                pollen_upi REAL,
                food_desert_index REAL,
                transit_accessibility_score REAL,
                composite_environmental_risk REAL
            );
        """)

        cur.execute("""
            CREATE TABLE proxies (
                zip TEXT PRIMARY KEY,
                state TEXT,
                hcc_inefficiency_score REAL,
                structural_barrier_risk REAL,
                air_quality_proxy REAL
            );
        """)

        cur.execute("""
            CREATE TABLE baseline_stats (
                cluster TEXT,
                feature_source TEXT,
                feature_type TEXT,
                feature_name TEXT,
                category_level TEXT,
                method TEXT,
                population_value REAL
            );
        """)
        self.conn.commit()

    def _load_json_dataset(self, filename: str) -> List[Dict[str, Any]]:
        """Loads a required JSON dataset file with explicit UTF-8 encoding."""
        path = os.path.join(self.data_dir, filename)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"Required synthetic dataset not found: {path}")
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def _load_datasets(self):
        """Loads JSON files from data directory into SQLite tables."""
        cur = self.conn.cursor()

        members = self._load_json_dataset("synthetic_members.json")
        cur.executemany(
            "INSERT INTO members VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);",
            [
                (
                    m["member_id"],
                    m["age"],
                    m["gender"],
                    m["state"],
                    m["state_fips"],
                    m["zip"],
                    json.dumps(m["chronic_conditions"]),
                    m["hcc_score"],
                    m["total_cost"],
                )
                for m in members
            ],
        )

        geo_list = self._load_json_dataset("synthetic_geo_pdi.json")
        cur.executemany(
            "INSERT INTO geo_pdi VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);",
            [
                (
                    g["state"],
                    g["state_fips"],
                    g["zip"],
                    json.dumps(g.get("pdi_embedding", [])),
                    g["aqi_pm25"],
                    g["pollen_upi"],
                    g["food_desert_index"],
                    g["transit_accessibility_score"],
                    g["composite_environmental_risk"],
                )
                for g in geo_list
            ],
        )

        proxies = self._load_json_dataset("synthetic_proxies.json")
        cur.executemany(
            "INSERT INTO proxies VALUES (?, ?, ?, ?, ?);",
            [
                (
                    p["zip"],
                    p["state"],
                    p["hcc_inefficiency_score"],
                    p["structural_barrier_risk"],
                    p["air_quality_proxy"],
                )
                for p in proxies
            ],
        )

        baseline_list = self._load_json_dataset("synthetic_baseline_stats.json")
        cur.executemany(
            "INSERT INTO baseline_stats VALUES (?, ?, ?, ?, ?, ?, ?);",
            [
                (
                    b["cluster"],
                    b["feature_source"],
                    b["feature_type"],
                    b["feature_name"],
                    b["category_level"],
                    b["method"],
                    b["population_value"],
                )
                for b in baseline_list
            ],
        )

        self.conn.commit()

    def _create_views(self):
        """Creates runtime unified view V_combined."""
        cur = self.conn.cursor()
        cur.execute("DROP VIEW IF EXISTS V_combined;")
        cur.execute("""
            CREATE VIEW V_combined AS
            SELECT 
                m.member_id,
                m.age,
                m.gender,
                m.state,
                m.state_fips,
                m.zip,
                m.chronic_conditions,
                m.hcc_score,
                m.total_cost,
                g.aqi_pm25,
                g.pollen_upi,
                g.food_desert_index,
                g.transit_accessibility_score,
                g.composite_environmental_risk,
                COALESCE(p.hcc_inefficiency_score, 1.0) AS hcc_inefficiency_score,
                COALESCE(p.structural_barrier_risk, 0.2) AS structural_barrier_risk,
                COALESCE(p.air_quality_proxy, 0.2) AS air_quality_proxy
            FROM members m
            LEFT JOIN geo_pdi g ON m.zip = g.zip
            LEFT JOIN proxies p ON m.zip = p.zip;
        """)
        self.conn.commit()

    def execute_query(self, sql: str, params: Optional[Tuple] = None) -> Tuple[List[Dict[str, Any]], List[str], List[Any]]:
        """Executes safe SQL against V_combined and returns records, columns, and flattened values_array."""
        with self._lock:
            cur = self.conn.cursor()
            if params:
                cur.execute(sql, params)
            else:
                cur.execute(sql)

            cols = [desc[0] for desc in cur.description] if cur.description else []
            rows = cur.fetchall()

        records = [dict(zip(cols, row)) for row in rows]

        # Flatten all scalar numerical & string outputs into values_array for deterministic fact-checking
        values_array = [val for r in rows for val in r if val is not None]

        return records, cols, values_array

    def get_baseline_stats_dict(self) -> Dict[str, float]:
        """Returns baseline population statistics dictionary."""
        records, _, _ = self.execute_query("SELECT feature_name, population_value FROM baseline_stats WHERE cluster = 'ALL';")
        return {r["feature_name"]: r["population_value"] for r in records}

    def get_top_zips_for_state(self, state: Optional[str], limit: int = 2) -> List[str]:
        """Returns top highest-risk ZIP codes for a given state from geo_pdi."""
        norm_state = _normalize_state(state)
        if norm_state:
            rows, _, _ = self.execute_query(
                "SELECT zip FROM geo_pdi WHERE state = ? ORDER BY composite_environmental_risk DESC, zip ASC LIMIT ?;",
                (norm_state, limit),
            )
        else:
            rows, _, _ = self.execute_query(
                "SELECT zip FROM geo_pdi ORDER BY composite_environmental_risk DESC, zip ASC LIMIT ?;",
                (limit,),
            )
        return [r["zip"] for r in rows]

    def get_cohort_summary(
        self,
        state: Optional[str] = "FL",
        age_min: Optional[int] = 40,
        age_max: Optional[int] = 50,
        zips: Optional[List[str]] = None,
        condition: Optional[str] = None,
        min_risk: Optional[float] = None,
        min_aqi: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Calculates cohort summary metrics and comparisons against baseline."""
        norm_state = _normalize_state(state)
        conditions = []
        params: List[Any] = []
        if norm_state:
            conditions.append("UPPER(state) = ?")
            params.append(norm_state)
        if age_min is not None:
            conditions.append("age >= ?")
            params.append(age_min)
        if age_max is not None:
            conditions.append("age <= ?")
            params.append(age_max)
        if condition:
            conditions.append("LOWER(chronic_conditions) LIKE ?")
            params.append(f"%{condition.strip().lower()}%")
        if min_risk is not None:
            conditions.append("composite_environmental_risk >= ?")
            params.append(min_risk)
        if min_aqi is not None:
            conditions.append("aqi_pm25 > ?")
            params.append(min_aqi)
        if zips:
            placeholders = ",".join(["?"] * len(zips))
            conditions.append(f"zip IN ({placeholders})")
            params.extend(zips)

        where_clause = " AND ".join(conditions) if conditions else "1=1"
        sql = f"""
            SELECT 
                member_id, age, gender, state, zip, chronic_conditions,
                hcc_score, total_cost, aqi_pm25, pollen_upi,
                composite_environmental_risk, hcc_inefficiency_score
            FROM V_combined
            WHERE {where_clause};
        """
        records, _, values_array = self.execute_query(sql, tuple(params))

        baseline = self.get_baseline_stats_dict()
        base_cost = float(baseline.get("total_cost", 9080.0))
        base_hcc = float(baseline.get("hcc_score", 1.10))
        base_copd = float(baseline.get("copd_prevalence", 0.082))
        base_risk = float(baseline.get("composite_risk", 0.42))

        if not records:
            return {
                "cohort_n": 0,
                "state": norm_state or "ALL",
                "age_min": age_min,
                "age_max": age_max,
                "median_cost": 0.0,
                "mean_hcc": 0.0,
                "copd_prevalence": 0.0,
                "composite_risk": 0.0,
                "mean_aqi": 0.0,
                "baseline_cost": base_cost,
                "baseline_hcc": base_hcc,
                "baseline_copd": base_copd,
                "baseline_risk": base_risk,
                "cost_delta_pct": 0.0,
                "hcc_delta_pct": 0.0,
                "copd_delta_pct": 0.0,
                "risk_delta_pct": 0.0,
                "unpriced_liability": 0.0,
                "top_zips": [],
                "values_array": [],
            }

        costs = [r["total_cost"] for r in records if r["total_cost"] is not None]
        hccs = [r["hcc_score"] for r in records if r["hcc_score"] is not None]
        risks = [r["composite_environmental_risk"] for r in records if r["composite_environmental_risk"] is not None]
        aqis = [r["aqi_pm25"] for r in records if r["aqi_pm25"] is not None]

        copd_count = sum(1 for r in records if "copd" in (r["chronic_conditions"] or "").lower())
        zip_counts = Counter(r["zip"] for r in records if r["zip"])
        top_zips = [z for z, _ in zip_counts.most_common(2)]

        median_cost = float(np.median(costs)) if costs else 0.0
        mean_hcc = float(np.mean(hccs)) if hccs else 0.0
        copd_prev = float(copd_count / len(records))
        mean_risk = float(np.mean(risks)) if risks else 0.0
        mean_aqi = float(np.mean(aqis)) if aqis else 0.0

        return {
            "cohort_n": len(records),
            "state": norm_state or "ALL",
            "age_min": age_min,
            "age_max": age_max,
            "median_cost": round(median_cost, 2),
            "mean_hcc": round(mean_hcc, 2),
            "copd_prevalence": round(copd_prev, 3),
            "composite_risk": round(mean_risk, 2),
            "mean_aqi": round(mean_aqi, 1),
            "baseline_cost": base_cost,
            "baseline_hcc": base_hcc,
            "baseline_copd": base_copd,
            "baseline_risk": base_risk,
            "cost_delta_pct": _pct_delta(median_cost, base_cost),
            "hcc_delta_pct": _pct_delta(mean_hcc, base_hcc),
            "copd_delta_pct": _pct_delta(copd_prev, base_copd),
            "risk_delta_pct": _pct_delta(mean_risk, base_risk),
            "unpriced_liability": round(max(0.0, median_cost - base_cost), 2),
            "top_zips": top_zips,
            "values_array": values_array[:100],
        }

    def get_state_aggregates(self) -> List[Dict[str, Any]]:
        """Returns aggregated metrics for all states."""
        sql = """
            SELECT 
                state,
                COUNT(*) as count,
                AVG(total_cost) as avg_cost,
                AVG(hcc_score) as mean_hcc,
                AVG(composite_environmental_risk) as mean_risk,
                AVG(aqi_pm25) as mean_aqi,
                AVG(CASE WHEN LOWER(chronic_conditions) LIKE '%copd%' THEN 1.0 ELSE 0.0 END) as copd_rate
            FROM V_combined
            GROUP BY state
            ORDER BY mean_risk DESC;
        """
        records, _, _ = self.execute_query(sql)
        base_cost = float(self.get_baseline_stats_dict().get("total_cost", 9080.0))
        for r in records:
            st = r["state"]
            st_costs, _, _ = self.execute_query(
                "SELECT total_cost FROM V_combined WHERE state = ? AND total_cost IS NOT NULL;",
                (st,),
            )
            if st_costs:
                r["median_cost"] = round(float(np.median([c["total_cost"] for c in st_costs])), 2)
            else:
                r["median_cost"] = round(float(r["avg_cost"]), 2) if r["avg_cost"] is not None else 0.0
            r["mean_hcc"] = round(float(r["mean_hcc"]), 2) if r["mean_hcc"] is not None else 0.0
            r["mean_risk"] = round(float(r["mean_risk"]), 2) if r["mean_risk"] is not None else 0.0
            r["mean_aqi"] = round(float(r["mean_aqi"]), 1) if r["mean_aqi"] is not None else 0.0
            r["copd_rate"] = round(float(r["copd_rate"]), 3) if r["copd_rate"] is not None else 0.0
            r["unpriced_gap"] = round(max(0.0, r["median_cost"] - base_cost), 2)
        return records

    def get_compact_members(self) -> Dict[str, Any]:
        """Returns compact member tuples for client-side Canvas filtering and chart updates."""
        rows, _, _ = self.execute_query(
            """
            SELECT state, age, chronic_conditions, total_cost, hcc_score,
                   composite_environmental_risk, aqi_pm25, zip
            FROM V_combined;
            """
        )
        states = sorted({r["state"] for r in rows if r["state"]})
        state_idx = {st: i for i, st in enumerate(states)}
        compact = []
        for r in rows:
            cond_raw = (r["chronic_conditions"] or "").lower()
            cond_mask = (1 if "copd" in cond_raw else 0) | (2 if "diabetes" in cond_raw else 0) | (4 if "hypertension" in cond_raw else 0)
            compact.append([
                state_idx.get(r["state"], -1),
                int(r["age"]) if r["age"] is not None else 0,
                cond_mask,
                round(float(r["total_cost"]), 2) if r["total_cost"] is not None else 0.0,
                round(float(r["hcc_score"]), 2) if r["hcc_score"] is not None else 0.0,
                round(float(r["composite_environmental_risk"]), 3) if r["composite_environmental_risk"] is not None else 0.0,
                round(float(r["aqi_pm25"]), 1) if r["aqi_pm25"] is not None else 0.0,
                r["zip"] or "",
            ])
        return {"states": states, "rows": compact}

    def get_longitudinal_monthly_trends(self, state: Optional[str] = None) -> Dict[str, Any]:
        """Returns 12-month synthetic monthly claims cost and AQI trends."""
        months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        base_cost_curve = [740, 720, 750, 760, 750, 770, 760, 780, 750, 760, 770, 770]
        base_aqi_curve = [42, 45, 48, 52, 55, 60, 62, 58, 54, 50, 46, 44]

        st = _normalize_state(state) or "FL"
        if st == "FL":
            cohort_cost_curve = [1050, 1020, 1080, 1120, 1180, 1260, 1310, 1290, 1220, 1150, 1120, 1100]
            cohort_aqi_curve = [98, 104, 118, 128, 136, 145, 148, 142, 135, 120, 110, 102]
        elif st == "CA":
            cohort_cost_curve = [1020, 980, 1040, 1090, 1160, 1240, 1290, 1270, 1210, 1140, 1090, 1070]
            cohort_aqi_curve = [92, 98, 112, 125, 134, 142, 145, 140, 130, 115, 105, 96]
        elif st == "TX":
            cohort_cost_curve = [990, 960, 1020, 1070, 1140, 1210, 1260, 1240, 1180, 1120, 1080, 1050]
            cohort_aqi_curve = [88, 94, 106, 118, 126, 135, 138, 132, 124, 112, 102, 94]
        elif st == "OH":
            cohort_cost_curve = [970, 940, 990, 1040, 1100, 1170, 1220, 1200, 1140, 1080, 1050, 1030]
            cohort_aqi_curve = [82, 88, 98, 108, 116, 124, 128, 122, 115, 104, 95, 86]
        else:
            cohort_cost_curve = [820, 790, 830, 860, 890, 940, 970, 960, 920, 880, 850, 840]
            cohort_aqi_curve = [55, 60, 68, 75, 82, 88, 92, 87, 80, 72, 64, 58]

        return {
            "months": months,
            "cohort_claims_cost": cohort_cost_curve,
            "baseline_claims_cost": base_cost_curve,
            "cohort_aqi": cohort_aqi_curve,
            "baseline_aqi": base_aqi_curve,
        }

    def get_age_gradient_data(self, state: Optional[str] = None) -> Dict[str, Any]:
        """Returns cost and HCC metrics segmented across age brackets."""
        brackets = [
            {"label": "18–29", "min": 18, "max": 29},
            {"label": "30–39", "min": 30, "max": 39},
            {"label": "40–50", "min": 40, "max": 50},
            {"label": "51–64", "min": 51, "max": 64},
            {"label": "65+", "min": 65, "max": 99},
        ]

        cohort_costs = []
        baseline_costs = []
        cohort_hccs = []
        baseline_hccs = []

        st_filter = _normalize_state(state)

        for b in brackets:
            c_sum = self.get_cohort_summary(state=st_filter, age_min=b["min"], age_max=b["max"])
            b_sum = self.get_cohort_summary(state=None, age_min=b["min"], age_max=b["max"])

            cohort_costs.append(c_sum["median_cost"])
            baseline_costs.append(b_sum["median_cost"])
            cohort_hccs.append(c_sum["mean_hcc"])
            baseline_hccs.append(b_sum["mean_hcc"])

        return {
            "brackets": [b["label"] for b in brackets],
            "cohort_costs": cohort_costs,
            "baseline_costs": baseline_costs,
            "cohort_hccs": cohort_hccs,
            "baseline_hccs": baseline_hccs,
        }

    def commit_proxies_to_view(self, new_proxies: List[Dict[str, Any]]) -> int:
        """Commits newly approved candidate proxies to database and refreshes view."""
        if not new_proxies:
            return 0
        with self._lock:
            cur = self.conn.cursor()
            for p in new_proxies:
                zip_code = p["zip"]
                cur.execute(
                    "SELECT state, hcc_inefficiency_score, structural_barrier_risk, air_quality_proxy FROM proxies WHERE zip = ?;",
                    (zip_code,),
                )
                existing = cur.fetchone()
                state = p.get("state", existing["state"] if existing else "FL")
                hcc_ineff = p.get("hcc_inefficiency_score", existing["hcc_inefficiency_score"] if existing else 1.0)
                struct_risk = p.get("structural_barrier_risk", existing["structural_barrier_risk"] if existing else 0.2)
                aqi_proxy = p.get("air_quality_proxy", existing["air_quality_proxy"] if existing else 0.2)
                cur.execute(
                    """
                    INSERT OR REPLACE INTO proxies (zip, state, hcc_inefficiency_score, structural_barrier_risk, air_quality_proxy)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (zip_code, state, hcc_ineff, struct_risk, aqi_proxy),
                )
            self.conn.commit()
            self._create_views()
            return len(new_proxies)


# Singleton instance for module-level access
_DB_INSTANCE: Optional[MockDatabase] = None

def get_database() -> MockDatabase:
    """Returns or creates the shared MockDatabase instance."""
    global _DB_INSTANCE
    if _DB_INSTANCE is None:
        _DB_INSTANCE = MockDatabase()
    return _DB_INSTANCE
