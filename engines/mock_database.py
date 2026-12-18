"""
Mock In-Memory Database Engine for Population Health Skill.
Loads synthetic JSON datasets into an in-memory SQLite database and serves
the runtime view V_combined with zero cloud dependencies.
"""

import bisect
import contextlib
import functools
import itertools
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
    ("65+", 65, 120),
)
_AGE_MIN_BOUND = AGE_BRACKETS[0][1]
_AGE_MAX_BOUND = AGE_BRACKETS[-1][2]
_AGE_UPPER_BOUNDS: Tuple[int, ...] = tuple(hi for _, _, hi in AGE_BRACKETS[:-1])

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


def _summarize_age_buckets(
    costs_buckets: List[List[float]],
    hcc_sums: List[float],
    hcc_cnts: List[int],
) -> Tuple[List[float], List[float]]:
    costs = [round(float(median(bucket)), 2) if bucket else 0.0 for bucket in costs_buckets]
    hccs = [
        round(hcc_sum / hcc_cnt, 2) if hcc_cnt else 0.0
        for hcc_sum, hcc_cnt in zip(hcc_sums, hcc_cnts)
    ]
    return costs, hccs


def normalize_state(state: Optional[str]) -> Optional[str]:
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
        with contextlib.closing(self.conn.cursor()) as cur:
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
        """Loads a required JSON dataset file with explicit UTF-8 (BOM-tolerant) encoding."""
        path = os.path.join(self.data_dir, filename)
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except (FileNotFoundError, IsADirectoryError) as exc:
            raise FileNotFoundError(f"Required synthetic dataset not found: {path}") from exc
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise ValueError(f"Dataset must be a JSON array of objects: {path}")
        return data

    def _load_datasets(self):
        """Loads JSON files from data directory into SQLite tables."""
        with contextlib.closing(self.conn.cursor()) as cur:
            members = self._load_json_dataset("synthetic_members.json")
            cond_json_cache: Dict[Tuple[str, ...], str] = {}

            def _encode_conditions(conds: List[str]) -> str:
                key = tuple(conds)
                encoded = cond_json_cache.get(key)
                if encoded is None:
                    encoded = json.dumps(conds)
                    cond_json_cache[key] = encoded
                return encoded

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
                        _encode_conditions(m["chronic_conditions"]),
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
        with contextlib.closing(self.conn.cursor()) as cur:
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
        with self._lock, contextlib.closing(self.conn.cursor()) as cur:
            cur.execute(sql, params) if params else cur.execute(sql)
            cols = [desc[0] for desc in cur.description] if cur.description else []
            rows = cur.fetchall()
        return rows, cols

    def _fetch_tuples(self, sql: str, params: Optional[Tuple] = None) -> List[Tuple[Any, ...]]:
        """Executes SQL under lock and returns plain tuples to avoid sqlite3.Row lookup overhead."""
        with self._lock, contextlib.closing(self.conn.cursor()) as cur:
            cur.row_factory = None
            cur.execute(sql, params) if params else cur.execute(sql)
            return cur.fetchall()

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
        if condition is not None:
            cond_clean = str(condition).strip().lower()
            if cond_clean:
                escaped = cond_clean.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                conditions.append("LOWER(chronic_conditions) LIKE ? ESCAPE '\\'")
                params.append(f"%{escaped}%")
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

        if values_array is not None:
            sample_values = values_array[:100]
        else:
            sample_values = list(
                itertools.islice(
                    (
                        val
                        for r in records
                        for val in (r.values() if isinstance(r, dict) else r)
                        if val is not None
                    ),
                    100,
                )
            )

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
            "cost_delta_pct": _pct_delta(median_cost, base_cost),
            "hcc_delta_pct": _pct_delta(mean_hcc, base_hcc),
            "copd_delta_pct": _pct_delta(copd_prev, base_copd),
            "risk_delta_pct": _pct_delta(mean_risk, base_risk),
            "unpriced_liability": round(max(0.0, median_cost - base_cost), 2),
            "top_zips": [z for z, _ in zip_counts.most_common(2)],
            "values_array": sample_values,
        }

    def get_cohort_count(
        self,
        state: Optional[str] = None,
        age_min: Optional[int] = None,
        age_max: Optional[int] = None,
    ) -> int:
        """Returns matching member count directly from the indexed members table."""
        conditions: List[str] = []
        params: List[Any] = []
        norm_state = normalize_state(state)
        if norm_state:
            conditions.append("UPPER(state) = ?")
            params.append(norm_state)
        if age_min is not None:
            conditions.append("age >= ?")
            params.append(age_min)
        if age_max is not None:
            conditions.append("age <= ?")
            params.append(age_max)
        where_clause = " AND ".join(conditions) if conditions else "1=1"
        rows = self._fetch_tuples(f"SELECT COUNT(*) FROM members WHERE {where_clause};", tuple(params))
        return int(rows[0][0]) if rows else 0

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
        cost_rows = self._fetch_tuples(
            "SELECT state, total_cost FROM members WHERE total_cost IS NOT NULL;"
        )
        costs_by_state: Dict[Any, List[float]] = defaultdict(list)
        for state_val, cost_val in cost_rows:
            costs_by_state[state_val].append(cost_val)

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
        rows = self._fetch_tuples(
            """
            SELECT state, age, chronic_conditions, total_cost, hcc_score,
                   composite_environmental_risk, aqi_pm25, zip
            FROM V_combined;
            """
        )
        states = sorted({state for state, *_ in rows if state})
        state_idx = {st: i for i, st in enumerate(states)}
        compact = []
        for state, age, chronic, total_cost, hcc_score, comp_risk, aqi_pm25, zip_code in rows:
            cond_raw = (chronic or "").lower()
            cond_mask = (
                (COND_BIT_COPD if "copd" in cond_raw else 0)
                | (COND_BIT_DIABETES if "diabetes" in cond_raw else 0)
                | (COND_BIT_HYPERTENSION if "hypertension" in cond_raw else 0)
            )
            compact.append([
                state_idx.get(state, -1),
                int(age) if age is not None else 0,
                cond_mask,
                _round_or_zero(total_cost, 2),
                _round_or_zero(hcc_score, 2),
                _round_or_zero(comp_risk, 3),
                _round_or_zero(aqi_pm25, 1),
                zip_code or "",
            ])
        return {"states": states, "rows": compact}

    def get_canvas_snapshot(self) -> Dict[str, Any]:
        """Computes all Canvas context aggregates in a single V_combined scan."""
        baseline = self.get_baseline_stats_dict()
        base_cost = float(baseline.get("total_cost", DEFAULT_BASELINE_STATS["total_cost"]))
        base_hcc = float(baseline.get("hcc_score", DEFAULT_BASELINE_STATS["hcc_score"]))
        base_copd = float(baseline.get("copd_prevalence", DEFAULT_BASELINE_STATS["copd_prevalence"]))
        base_risk = float(baseline.get("composite_risk", DEFAULT_BASELINE_STATS["composite_risk"]))

        rows = self._fetch_tuples(
            """
            SELECT state, age, chronic_conditions, total_cost, hcc_score,
                   composite_environmental_risk, aqi_pm25, zip
            FROM V_combined;
            """
        )
        states = sorted({state for state, *_ in rows if state})
        state_idx = {st: i for i, st in enumerate(states)}

        compact_rows: List[List[Any]] = []
        all_costs: List[float] = []
        all_hcc_sum = all_risk_sum = all_aqi_sum = 0.0
        all_hcc_cnt = all_risk_cnt = all_aqi_cnt = all_copd_cnt = 0

        fl_n = 0
        fl_costs: List[float] = []
        fl_hcc_sum = fl_risk_sum = fl_aqi_sum = 0.0
        fl_hcc_cnt = fl_risk_cnt = fl_aqi_cnt = fl_copd_cnt = 0
        fl_zips: Counter = Counter()

        st_buckets: Dict[Any, List[Any]] = {}
        num_brackets = len(AGE_BRACKETS)
        age_costs_buckets: List[List[float]] = [[] for _ in range(num_brackets)]
        age_hcc_sums = [0.0] * num_brackets
        age_hcc_cnts = [0] * num_brackets

        for state, age, chronic, total_cost, hcc_score, comp_risk, aqi_pm25, zip_code in rows:
            cond_raw = (chronic or "").lower()
            has_copd = "copd" in cond_raw
            cond_mask = (
                (COND_BIT_COPD if has_copd else 0)
                | (COND_BIT_DIABETES if "diabetes" in cond_raw else 0)
                | (COND_BIT_HYPERTENSION if "hypertension" in cond_raw else 0)
            )
            compact_rows.append([
                state_idx.get(state, -1),
                int(age) if age is not None else 0,
                cond_mask,
                _round_or_zero(total_cost, 2),
                _round_or_zero(hcc_score, 2),
                _round_or_zero(comp_risk, 3),
                _round_or_zero(aqi_pm25, 1),
                zip_code or "",
            ])

            # Per-state bucket: [count, costs, hcc_sum, hcc_cnt, risk_sum, risk_cnt, aqi_sum, aqi_cnt, copd_cnt]
            bucket = st_buckets.get(state)
            if bucket is None:
                bucket = [0, [], 0.0, 0, 0.0, 0, 0.0, 0, 0]
                st_buckets[state] = bucket
            bucket[0] += 1

            if total_cost is not None:
                all_costs.append(total_cost)
                bucket[1].append(total_cost)
            if hcc_score is not None:
                all_hcc_sum += hcc_score
                all_hcc_cnt += 1
                bucket[2] += hcc_score
                bucket[3] += 1
            if comp_risk is not None:
                all_risk_sum += comp_risk
                all_risk_cnt += 1
                bucket[4] += comp_risk
                bucket[5] += 1
            if aqi_pm25 is not None:
                all_aqi_sum += aqi_pm25
                all_aqi_cnt += 1
                bucket[6] += aqi_pm25
                bucket[7] += 1
            if has_copd:
                all_copd_cnt += 1
                bucket[8] += 1

            if age is not None and _AGE_MIN_BOUND <= age <= _AGE_MAX_BOUND:
                b_idx = bisect.bisect_left(_AGE_UPPER_BOUNDS, age)
                if total_cost is not None:
                    age_costs_buckets[b_idx].append(total_cost)
                if hcc_score is not None:
                    age_hcc_sums[b_idx] += hcc_score
                    age_hcc_cnts[b_idx] += 1

            if state and state.upper() == "FL" and age is not None and 40 <= age <= 50:
                fl_n += 1
                if total_cost is not None:
                    fl_costs.append(total_cost)
                if hcc_score is not None:
                    fl_hcc_sum += hcc_score
                    fl_hcc_cnt += 1
                if comp_risk is not None:
                    fl_risk_sum += comp_risk
                    fl_risk_cnt += 1
                if aqi_pm25 is not None:
                    fl_aqi_sum += aqi_pm25
                    fl_aqi_cnt += 1
                if has_copd:
                    fl_copd_cnt += 1
                if zip_code:
                    fl_zips[zip_code] += 1

        state_agg_pairs: List[Tuple[float, Dict[str, Any]]] = []
        for st_key, (cnt, st_costs, h_sum, h_cnt, r_sum, r_cnt, a_sum, a_cnt, c_cnt) in st_buckets.items():
            raw_risk = (r_sum / r_cnt) if r_cnt else -1.0
            med_cost = round(float(median(st_costs)), 2) if st_costs else 0.0
            state_agg_pairs.append((
                raw_risk,
                {
                    "state": st_key,
                    "count": cnt,
                    "median_cost": med_cost,
                    "mean_hcc": round(h_sum / h_cnt, 2) if h_cnt else 0.0,
                    "mean_risk": round(r_sum / r_cnt, 2) if r_cnt else 0.0,
                    "mean_aqi": round(a_sum / a_cnt, 1) if a_cnt else 0.0,
                    "copd_rate": round(c_cnt / cnt, 3) if cnt else 0.0,
                    "unpriced_gap": round(max(0.0, med_cost - base_cost), 2),
                },
            ))
        state_agg_pairs.sort(key=lambda item: item[0], reverse=True)
        state_aggs = [item[1] for item in state_agg_pairs]

        def _build_summary(
            st_label: str,
            age_min_val: Optional[int],
            age_max_val: Optional[int],
            n: int,
            costs_list: List[float],
            h_sum: float,
            h_cnt: int,
            r_sum: float,
            r_cnt: int,
            a_sum: float,
            a_cnt: int,
            c_cnt: int,
            zips_counter: Optional[Counter],
        ) -> Dict[str, Any]:
            if not n:
                return {
                    "cohort_n": 0,
                    "state": st_label,
                    "age_min": age_min_val,
                    "age_max": age_max_val,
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
                }
            med = float(median(costs_list)) if costs_list else 0.0
            mhcc = (h_sum / h_cnt) if h_cnt else 0.0
            cprev = c_cnt / n
            mrisk = (r_sum / r_cnt) if r_cnt else 0.0
            maqi = (a_sum / a_cnt) if a_cnt else 0.0
            return {
                "cohort_n": n,
                "state": st_label,
                "age_min": age_min_val,
                "age_max": age_max_val,
                "median_cost": round(med, 2),
                "mean_hcc": round(mhcc, 2),
                "copd_prevalence": round(cprev, 3),
                "composite_risk": round(mrisk, 2),
                "mean_aqi": round(maqi, 1),
                "baseline_cost": base_cost,
                "baseline_hcc": base_hcc,
                "baseline_copd": base_copd,
                "baseline_risk": base_risk,
                "cost_delta_pct": _pct_delta(med, base_cost),
                "hcc_delta_pct": _pct_delta(mhcc, base_hcc),
                "copd_delta_pct": _pct_delta(cprev, base_copd),
                "risk_delta_pct": _pct_delta(mrisk, base_risk),
                "unpriced_liability": round(max(0.0, med - base_cost), 2),
                "top_zips": [z for z, _ in zips_counter.most_common(2)] if zips_counter else [],
            }

        all_summary = _build_summary(
            "ALL", None, None, len(rows), all_costs,
            all_hcc_sum, all_hcc_cnt, all_risk_sum, all_risk_cnt,
            all_aqi_sum, all_aqi_cnt, all_copd_cnt, None,
        )
        fl_summary = _build_summary(
            "FL", 40, 50, fl_n, fl_costs,
            fl_hcc_sum, fl_hcc_cnt, fl_risk_sum, fl_risk_cnt,
            fl_aqi_sum, fl_aqi_cnt, fl_copd_cnt, fl_zips,
        )
        base_age_costs, _ = _summarize_age_buckets(age_costs_buckets, age_hcc_sums, age_hcc_cnts)

        return {
            "baseline": {
                "total_cost": base_cost,
                "hcc_score": base_hcc,
                "copd_prevalence": base_copd,
                "composite_risk": base_risk,
            },
            "state_aggs": state_aggs,
            "all_summary": all_summary,
            "fl_summary": fl_summary,
            "compact_members": {"states": states, "rows": compact_rows},
            "age_gradients_base": {
                "brackets": [label for label, _, _ in AGE_BRACKETS],
                "base_costs": base_age_costs,
            },
        }

    def get_longitudinal_monthly_trends(self, state: Optional[str] = None) -> Dict[str, Any]:
        """Returns 12-month synthetic monthly claims cost and AQI trends."""
        st = normalize_state(state)
        if st is None:
            cohort_cost_curve = MONTHLY_TREND_BASELINE_COST
            cohort_aqi_curve = MONTHLY_TREND_BASELINE_AQI
        else:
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

        rows = self._fetch_tuples(
            "SELECT UPPER(state), age, total_cost, hcc_score FROM members WHERE age BETWEEN ? AND ?;",
            (_AGE_MIN_BOUND, _AGE_MAX_BOUND),
        )
        for st_upper, age, cost, hcc in rows:
            idx = bisect.bisect_left(_AGE_UPPER_BOUNDS, age)
            if cost is not None:
                base_costs_buckets[idx].append(cost)
            if hcc is not None:
                base_hcc_sums[idx] += hcc
                base_hcc_cnts[idx] += 1

            if cohort_costs_buckets is not None and st_upper == st_filter:
                if cost is not None:
                    cohort_costs_buckets[idx].append(cost)
                if hcc is not None:
                    cohort_hcc_sums[idx] += hcc
                    cohort_hcc_cnts[idx] += 1

        baseline_costs, baseline_hccs = _summarize_age_buckets(
            base_costs_buckets, base_hcc_sums, base_hcc_cnts
        )
        if cohort_costs_buckets is None:
            cohort_costs = list(baseline_costs)
            cohort_hccs = list(baseline_hccs)
        else:
            cohort_costs, cohort_hccs = _summarize_age_buckets(
                cohort_costs_buckets, cohort_hcc_sums, cohort_hcc_cnts
            )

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
        # Named placeholders preserve explicit NULLs in ON CONFLICT (excluded.* would see VALUES defaults)
        rows_to_upsert = [
            {
                "zip": p["zip"],
                "state": p.get("state"),
                "hcc_inefficiency_score": p.get("hcc_inefficiency_score"),
                "structural_barrier_risk": p.get("structural_barrier_risk"),
                "air_quality_proxy": p.get("air_quality_proxy"),
            }
            for p in new_proxies
        ]
        with self._lock, contextlib.closing(self.conn.cursor()) as cur:
            cur.executemany(
                """
                INSERT INTO proxies (zip, state, hcc_inefficiency_score, structural_barrier_risk, air_quality_proxy)
                VALUES (
                    :zip,
                    COALESCE(:state, 'FL'),
                    COALESCE(:hcc_inefficiency_score, 1.0),
                    COALESCE(:structural_barrier_risk, 0.2),
                    COALESCE(:air_quality_proxy, 0.2)
                )
                ON CONFLICT(zip) DO UPDATE SET
                    state = COALESCE(:state, proxies.state),
                    hcc_inefficiency_score = COALESCE(:hcc_inefficiency_score, proxies.hcc_inefficiency_score),
                    structural_barrier_risk = COALESCE(:structural_barrier_risk, proxies.structural_barrier_risk),
                    air_quality_proxy = COALESCE(:air_quality_proxy, proxies.air_quality_proxy);
                """,
                rows_to_upsert,
            )
            self.conn.commit()
            return len(new_proxies)


@functools.lru_cache(maxsize=1)
def get_database() -> MockDatabase:
    """Returns or creates the shared MockDatabase instance."""
    return MockDatabase()
