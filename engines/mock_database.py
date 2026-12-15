"""
Mock In-Memory Database Engine for Population Health Skill.
Loads synthetic JSON datasets into an in-memory SQLite database and serves
the runtime view V_combined with zero cloud dependencies.
"""

import functools
import json
import os
import sqlite3
import threading
from collections import Counter, defaultdict
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")

COND_BIT_COPD = 1
COND_BIT_DIABETES = 2
COND_BIT_HYPERTENSION = 4

DEFAULT_BASELINE_STATS: Dict[str, float] = {
    "total_cost": 9080.0,
    "hcc_score": 1.10,
    "copd_prevalence": 0.082,
    "composite_risk": 0.42,
    "aqi_pm25": 52.5,
}

AGE_BRACKETS: Tuple[Tuple[str, int, int], ...] = (
    ("18–29", 18, 29),
    ("30–39", 30, 39),
    ("40–50", 40, 50),
    ("51–64", 51, 64),
    ("65+", 65, 99),
)

MONTHLY_TREND_MONTHS: Tuple[str, ...] = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
)
MONTHLY_TREND_BASELINE_COST: Tuple[int, ...] = (
    740, 720, 750, 760, 750, 770, 760, 780, 750, 760, 770, 770
)
MONTHLY_TREND_BASELINE_AQI: Tuple[int, ...] = (
    42, 45, 48, 52, 55, 60, 62, 58, 54, 50, 46, 44
)
MONTHLY_TREND_CURVES: Dict[str, Tuple[Tuple[int, ...], Tuple[int, ...]]] = {
    "FL": (
        (1050, 1020, 1080, 1120, 1180, 1260, 1310, 1290, 1220, 1150, 1120, 1100),
        (98, 104, 118, 128, 136, 145, 148, 142, 135, 120, 110, 102),
    ),
    "CA": (
        (1020, 980, 1040, 1090, 1160, 1240, 1290, 1270, 1210, 1140, 1090, 1070),
        (92, 98, 112, 125, 134, 142, 145, 140, 130, 115, 105, 96),
    ),
    "TX": (
        (990, 960, 1020, 1070, 1140, 1210, 1260, 1240, 1180, 1120, 1080, 1050),
        (88, 94, 106, 118, 126, 135, 138, 132, 124, 112, 102, 94),
    ),
    "OH": (
        (970, 940, 990, 1040, 1100, 1170, 1220, 1200, 1140, 1080, 1050, 1030),
        (82, 88, 98, 108, 116, 124, 128, 122, 115, 104, 95, 86),
    ),
}
DEFAULT_MONTHLY_CURVE: Tuple[Tuple[int, ...], Tuple[int, ...]] = (
    (820, 790, 830, 860, 890, 940, 970, 960, 920, 880, 850, 840),
    (55, 60, 68, 75, 82, 88, 92, 87, 80, 72, 64, 58),
)


def _pct_delta(value: float, baseline: float) -> float:
    """Computes percentage change relative to baseline, returning 0.0 if baseline is zero."""
    if not baseline:
        return 0.0
    return round(((value - baseline) / baseline) * 100, 1)


def _round_or_zero(value: Any, digits: int) -> float:
    return round(float(value), digits) if value is not None else 0.0


def normalize_state(state: Optional[str]) -> Optional[str]:
    """Normalizes state codes to uppercase, treating blank or 'ALL' as unfiltered."""
    if not isinstance(state, str):
        return None
    cleaned = state.strip().upper()
    if not cleaned or cleaned == "ALL":
        return None
    return cleaned


_normalize_state = normalize_state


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
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (FileNotFoundError, IsADirectoryError) as exc:
            raise FileNotFoundError(f"Required synthetic dataset not found: {path}") from exc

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

        cur.execute("CREATE INDEX idx_members_upper_state_age ON members(UPPER(state), age);")
        cur.execute("CREATE INDEX idx_members_zip ON members(zip);")
        cur.execute("CREATE INDEX idx_geo_pdi_state_risk ON geo_pdi(state, composite_environmental_risk DESC, zip);")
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

    def _fetch_rows(self, sql: str, params: Optional[Tuple] = None) -> Tuple[List[sqlite3.Row], List[str]]:
        """Executes SQL under lock and returns raw SQLite rows and column names."""
        with self._lock:
            cur = self.conn.cursor()
            if params:
                cur.execute(sql, params)
            else:
                cur.execute(sql)
            cols = [desc[0] for desc in cur.description] if cur.description else []
            rows = cur.fetchall()
        return rows, cols

    def execute_query(self, sql: str, params: Optional[Tuple] = None) -> Tuple[List[Dict[str, Any]], List[str], List[Any]]:
        """Executes safe SQL against V_combined and returns records, columns, and flattened values_array."""
        rows, cols = self._fetch_rows(sql, params)
        records = [dict(zip(cols, row)) for row in rows]
        values_array = [val for r in rows for val in r if val is not None]
        return records, cols, values_array

    def get_baseline_stats_dict(self) -> Dict[str, float]:
        """Returns baseline population statistics dictionary."""
        rows, _ = self._fetch_rows(
            "SELECT feature_name, population_value FROM baseline_stats WHERE cluster = 'ALL';"
        )
        return {r["feature_name"]: r["population_value"] for r in rows}

    def get_top_zips_for_state(self, state: Optional[str], limit: int = 2) -> List[str]:
        """Returns top highest-risk ZIP codes for a given state from geo_pdi."""
        norm_state = normalize_state(state)
        if norm_state:
            rows, _ = self._fetch_rows(
                "SELECT zip FROM geo_pdi WHERE state = ? ORDER BY composite_environmental_risk DESC, zip ASC LIMIT ?;",
                (norm_state, limit),
            )
        else:
            rows, _ = self._fetch_rows(
                "SELECT zip FROM geo_pdi ORDER BY composite_environmental_risk DESC, zip ASC LIMIT ?;",
                (limit,),
            )
        return [r["zip"] for r in rows]

    @staticmethod
    def build_cohort_query(
        state: Optional[str] = None,
        age_min: Optional[int] = None,
        age_max: Optional[int] = None,
        zips: Optional[List[str]] = None,
        condition: Optional[str] = None,
        min_risk: Optional[float] = None,
        min_aqi: Optional[float] = None,
        order_by: Optional[str] = None,
    ) -> Tuple[str, List[Any]]:
        """Builds a parameterized cohort SELECT query against V_combined."""
        norm_state = normalize_state(state)
        conditions: List[str] = []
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
            params.append(f"%{str(condition).strip().lower()}%")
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
        order_clause = f"\n            ORDER BY {order_by}" if order_by else ""
        sql = f"""
            SELECT
                member_id, age, gender, state, zip, chronic_conditions,
                hcc_score, total_cost, aqi_pm25, pollen_upi,
                composite_environmental_risk, hcc_inefficiency_score
            FROM V_combined
            WHERE {where_clause}{order_clause};
        """
        return sql, params

    def summarize_cohort_records(
        self,
        records: List[Any],
        values_array: Optional[List[Any]],
        state: Optional[str],
        age_min: Optional[int],
        age_max: Optional[int],
    ) -> Dict[str, Any]:
        """Aggregates cohort rows into the standard summary schema against population baseline."""
        norm_state = normalize_state(state)
        baseline = self.get_baseline_stats_dict()
        base_cost = float(baseline.get("total_cost", DEFAULT_BASELINE_STATS["total_cost"]))
        base_hcc = float(baseline.get("hcc_score", DEFAULT_BASELINE_STATS["hcc_score"]))
        base_copd = float(baseline.get("copd_prevalence", DEFAULT_BASELINE_STATS["copd_prevalence"]))
        base_risk = float(baseline.get("composite_risk", DEFAULT_BASELINE_STATS["composite_risk"]))

        cohort_n = len(records)
        if not cohort_n:
            median_cost = mean_hcc = copd_prev = mean_risk = mean_aqi = 0.0
            cost_delta = hcc_delta = copd_delta = risk_delta = 0.0
            unpriced_liability = 0.0
            top_zips: List[str] = []
            sample_values: List[Any] = []
        else:
            costs: List[float] = []
            hcc_sum = risk_sum = aqi_sum = 0.0
            hcc_cnt = risk_cnt = aqi_cnt = copd_cnt = 0
            zip_counts: Counter = Counter()

            for r in records:
                cost = r["total_cost"]
                if cost is not None:
                    costs.append(cost)
                hcc = r["hcc_score"]
                if hcc is not None:
                    hcc_sum += hcc
                    hcc_cnt += 1
                risk = r["composite_environmental_risk"]
                if risk is not None:
                    risk_sum += risk
                    risk_cnt += 1
                aqi = r["aqi_pm25"]
                if aqi is not None:
                    aqi_sum += aqi
                    aqi_cnt += 1
                if "copd" in (r["chronic_conditions"] or "").lower():
                    copd_cnt += 1
                zip_code = r["zip"]
                if zip_code:
                    zip_counts[zip_code] += 1

            median_cost = float(median(costs)) if costs else 0.0
            mean_hcc = (hcc_sum / hcc_cnt) if hcc_cnt else 0.0
            copd_prev = copd_cnt / cohort_n
            mean_risk = (risk_sum / risk_cnt) if risk_cnt else 0.0
            mean_aqi = (aqi_sum / aqi_cnt) if aqi_cnt else 0.0

            cost_delta = _pct_delta(median_cost, base_cost)
            hcc_delta = _pct_delta(mean_hcc, base_hcc)
            copd_delta = _pct_delta(copd_prev, base_copd)
            risk_delta = _pct_delta(mean_risk, base_risk)
            unpriced_liability = round(max(0.0, median_cost - base_cost), 2)
            top_zips = [z for z, _ in zip_counts.most_common(2)]

            if values_array is not None:
                sample_values = values_array[:100]
            else:
                sample_values = []
                for r in records:
                    for val in r:
                        if val is not None:
                            sample_values.append(val)
                            if len(sample_values) == 100:
                                break
                    if len(sample_values) == 100:
                        break

        return {
            "cohort_n": cohort_n,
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
            "cost_delta_pct": cost_delta,
            "hcc_delta_pct": hcc_delta,
            "copd_delta_pct": copd_delta,
            "risk_delta_pct": risk_delta,
            "unpriced_liability": unpriced_liability,
            "top_zips": top_zips,
            "values_array": sample_values,
        }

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
        sql, params = self.build_cohort_query(
            state=state,
            age_min=age_min,
            age_max=age_max,
            zips=zips,
            condition=condition,
            min_risk=min_risk,
            min_aqi=min_aqi,
        )
        rows, _ = self._fetch_rows(sql, tuple(params))
        return self.summarize_cohort_records(rows, None, state, age_min, age_max)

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
        agg_rows, cols = self._fetch_rows(sql)
        records = [dict(zip(cols, row)) for row in agg_rows]

        # Batch cost fetch from members (V_combined LEFT JOINs on unique zip PKs preserve row multiplicity)
        cost_rows, _ = self._fetch_rows(
            "SELECT state, total_cost FROM members WHERE total_cost IS NOT NULL;"
        )
        costs_by_state: Dict[Any, List[float]] = defaultdict(list)
        for row in cost_rows:
            costs_by_state[row["state"]].append(row["total_cost"])

        base_cost = float(self.get_baseline_stats_dict().get("total_cost", DEFAULT_BASELINE_STATS["total_cost"]))
        for r in records:
            st_costs = costs_by_state.get(r["state"])
            r["median_cost"] = round(float(median(st_costs)), 2) if st_costs else 0.0
            r["mean_hcc"] = _round_or_zero(r["mean_hcc"], 2)
            r["mean_risk"] = _round_or_zero(r["mean_risk"], 2)
            r["mean_aqi"] = _round_or_zero(r["mean_aqi"], 1)
            r["copd_rate"] = _round_or_zero(r["copd_rate"], 3)
            r["unpriced_gap"] = round(max(0.0, r["median_cost"] - base_cost), 2)
        return records

    def get_compact_members(self) -> Dict[str, Any]:
        """Returns compact member tuples for client-side Canvas filtering and chart updates."""
        rows, _ = self._fetch_rows(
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
            cond_mask = (
                (COND_BIT_COPD if "copd" in cond_raw else 0)
                | (COND_BIT_DIABETES if "diabetes" in cond_raw else 0)
                | (COND_BIT_HYPERTENSION if "hypertension" in cond_raw else 0)
            )
            compact.append([
                state_idx.get(r["state"], -1),
                int(r["age"]) if r["age"] is not None else 0,
                cond_mask,
                _round_or_zero(r["total_cost"], 2),
                _round_or_zero(r["hcc_score"], 2),
                _round_or_zero(r["composite_environmental_risk"], 3),
                _round_or_zero(r["aqi_pm25"], 1),
                r["zip"] or "",
            ])
        return {"states": states, "rows": compact}

    def get_longitudinal_monthly_trends(self, state: Optional[str] = None) -> Dict[str, Any]:
        """Returns 12-month synthetic monthly claims cost and AQI trends."""
        st = normalize_state(state) or "FL"
        cohort_cost_curve, cohort_aqi_curve = MONTHLY_TREND_CURVES.get(st, DEFAULT_MONTHLY_CURVE)
        return {
            "months": list(MONTHLY_TREND_MONTHS),
            "cohort_claims_cost": list(cohort_cost_curve),
            "baseline_claims_cost": list(MONTHLY_TREND_BASELINE_COST),
            "cohort_aqi": list(cohort_aqi_curve),
            "baseline_aqi": list(MONTHLY_TREND_BASELINE_AQI),
        }

    def get_age_gradient_data(self, state: Optional[str] = None) -> Dict[str, Any]:
        """Returns cost and HCC metrics segmented across age brackets."""
        st_filter = normalize_state(state)
        num_brackets = len(AGE_BRACKETS)
        base_costs_buckets: List[List[float]] = [[] for _ in range(num_brackets)]
        base_hcc_sums = [0.0] * num_brackets
        base_hcc_cnts = [0] * num_brackets

        cohort_costs_buckets: Optional[List[List[float]]] = (
            [[] for _ in range(num_brackets)] if st_filter else None
        )
        cohort_hcc_sums = [0.0] * num_brackets
        cohort_hcc_cnts = [0] * num_brackets

        rows, _ = self._fetch_rows(
            "SELECT UPPER(state) AS st, age, total_cost, hcc_score FROM members WHERE age BETWEEN 18 AND 99;"
        )
        for row in rows:
            age = row["age"]
            if age <= 29:
                idx = 0
            elif age <= 39:
                idx = 1
            elif age <= 50:
                idx = 2
            elif age <= 64:
                idx = 3
            else:
                idx = 4

            cost = row["total_cost"]
            hcc = row["hcc_score"]
            if cost is not None:
                base_costs_buckets[idx].append(cost)
            if hcc is not None:
                base_hcc_sums[idx] += hcc
                base_hcc_cnts[idx] += 1

            if cohort_costs_buckets is not None and row["st"] == st_filter:
                if cost is not None:
                    cohort_costs_buckets[idx].append(cost)
                if hcc is not None:
                    cohort_hcc_sums[idx] += hcc
                    cohort_hcc_cnts[idx] += 1

        baseline_costs = [
            round(float(median(bucket)), 2) if bucket else 0.0 for bucket in base_costs_buckets
        ]
        baseline_hccs = [
            round(base_hcc_sums[i] / base_hcc_cnts[i], 2) if base_hcc_cnts[i] else 0.0
            for i in range(num_brackets)
        ]

        if cohort_costs_buckets is None:
            cohort_costs = list(baseline_costs)
            cohort_hccs = list(baseline_hccs)
        else:
            cohort_costs = [
                round(float(median(bucket)), 2) if bucket else 0.0 for bucket in cohort_costs_buckets
            ]
            cohort_hccs = [
                round(cohort_hcc_sums[i] / cohort_hcc_cnts[i], 2) if cohort_hcc_cnts[i] else 0.0
                for i in range(num_brackets)
            ]

        return {
            "brackets": [label for label, _, _ in AGE_BRACKETS],
            "cohort_costs": cohort_costs,
            "baseline_costs": baseline_costs,
            "cohort_hccs": cohort_hccs,
            "baseline_hccs": baseline_hccs,
        }

    def commit_proxies_to_view(self, new_proxies: List[Dict[str, Any]]) -> int:
        """Commits newly approved candidate proxies into the proxies table backing V_combined."""
        if not new_proxies:
            return 0
        rows_to_upsert = [
            (
                p["zip"],
                p.get("state"),
                p.get("hcc_inefficiency_score"),
                p.get("structural_barrier_risk"),
                p.get("air_quality_proxy"),
                p.get("state"),
                p.get("hcc_inefficiency_score"),
                p.get("structural_barrier_risk"),
                p.get("air_quality_proxy"),
            )
            for p in new_proxies
        ]
        with self._lock:
            cur = self.conn.cursor()
            cur.executemany(
                """
                INSERT INTO proxies (zip, state, hcc_inefficiency_score, structural_barrier_risk, air_quality_proxy)
                VALUES (
                    ?,
                    COALESCE(?, 'FL'),
                    COALESCE(?, 1.0),
                    COALESCE(?, 0.2),
                    COALESCE(?, 0.2)
                )
                ON CONFLICT(zip) DO UPDATE SET
                    state = COALESCE(?, proxies.state),
                    hcc_inefficiency_score = COALESCE(?, proxies.hcc_inefficiency_score),
                    structural_barrier_risk = COALESCE(?, proxies.structural_barrier_risk),
                    air_quality_proxy = COALESCE(?, proxies.air_quality_proxy);
                """,
                rows_to_upsert,
            )
            self.conn.commit()
            return len(new_proxies)


@functools.lru_cache(maxsize=1)
def get_database() -> MockDatabase:
    """Returns or creates the shared MockDatabase instance."""
    return MockDatabase()
