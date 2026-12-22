"""
Mock In-Memory Database Engine for Population Health Skill.
Loads synthetic JSON datasets into an in-memory SQLite database and serves
the runtime view V_combined with zero cloud dependencies.
"""

import bisect
import contextlib
import functools
import json
import os
import sqlite3
import threading
from collections import Counter, defaultdict
from statistics import median
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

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

_COHORT_QUERY_COLUMNS: Tuple[str, ...] = (
    "member_id",
    "age",
    "gender",
    "state",
    "zip",
    "chronic_conditions",
    "hcc_score",
    "total_cost",
    "aqi_pm25",
    "pollen_upi",
    "composite_environmental_risk",
    "hcc_inefficiency_score",
)
_COHORT_SELECT_CLAUSE = ", ".join(_COHORT_QUERY_COLUMNS)
_COHORT_COL_IDX: Dict[str, int] = {col: i for i, col in enumerate(_COHORT_QUERY_COLUMNS)}
_COHORT_TUPLE_KEYS: Tuple[int, ...] = (
    _COHORT_COL_IDX["zip"],
    _COHORT_COL_IDX["chronic_conditions"],
    _COHORT_COL_IDX["hcc_score"],
    _COHORT_COL_IDX["total_cost"],
    _COHORT_COL_IDX["aqi_pm25"],
    _COHORT_COL_IDX["composite_environmental_risk"],
)
_COHORT_MAPPING_KEYS: Tuple[str, ...] = (
    "zip",
    "chronic_conditions",
    "hcc_score",
    "total_cost",
    "aqi_pm25",
    "composite_environmental_risk",
)
_ALLOWED_ORDER_BY_COLS: Dict[str, str] = {col: col for col in _COHORT_QUERY_COLUMNS}
_ALLOWED_ORDER_DIRS: Dict[str, str] = {"ASC": "ASC", "DESC": "DESC"}


def _validate_order_by(order_by: str) -> str:
    """Validates and normalizes an ORDER BY clause against the cohort column allowlist."""
    if not isinstance(order_by, str):
        raise ValueError("order_by must be a string")
    parts = order_by.strip().split()
    if len(parts) == 1:
        raw_col, raw_dir = parts[0], "ASC"
    elif len(parts) == 2:
        raw_col, raw_dir = parts
    else:
        raise ValueError(f"Invalid order_by clause: {order_by!r}")
    safe_col = _ALLOWED_ORDER_BY_COLS.get(raw_col.lower())
    safe_dir = _ALLOWED_ORDER_DIRS.get(raw_dir.upper())
    if safe_col is None or safe_dir is None:
        raise ValueError(f"Unsupported order_by clause: {order_by!r}")
    return f"{safe_col} {safe_dir}"


def _pct_delta(value: float, baseline: float) -> float:
    """Computes percentage change relative to baseline, returning 0.0 if baseline is zero."""
    if not baseline:
        return 0.0
    return round(((value - baseline) / baseline) * 100, 1)


def _sample_non_null_values(records: List[Any], limit: int = 100) -> List[Any]:
    """Collects up to `limit` non-null values across record dicts, tuples, or sqlite3.Row."""
    out: List[Any] = []
    for r in records:
        vals = r.values() if isinstance(r, dict) else r
        for val in vals:
            if val is not None:
                out.append(val)
                if len(out) >= limit:
                    return out
    return out


def normalize_state(state: Optional[str]) -> Optional[str]:
    """Normalizes state codes to uppercase, treating blank or 'ALL' as unfiltered."""
    if not isinstance(state, str):
        return None
    cleaned = state.strip().upper()
    if not cleaned or cleaned == "ALL":
        return None
    return cleaned


def normalize_state_label(state: Optional[str], default: str = "FL") -> str:
    """Normalizes a state display/API code to uppercase while preserving 'ALL'."""
    if isinstance(state, str):
        cleaned = state.strip().upper()
        if cleaned:
            return cleaned
    return default


class _Baselines(NamedTuple):
    total_cost: float
    hcc_score: float
    copd_prevalence: float
    composite_risk: float


class _AgeBracketStats:
    """Tracks per-age-bracket cost lists and HCC averages across AGE_BRACKETS."""

    __slots__ = ("costs", "hcc_sums", "hcc_cnts")

    def __init__(self, num_brackets: int):
        self.costs: List[List[float]] = [[] for _ in range(num_brackets)]
        self.hcc_sums = [0.0] * num_brackets
        self.hcc_cnts = [0] * num_brackets

    def add(self, idx: int, cost: Optional[float], hcc: Optional[float]) -> None:
        if cost is not None:
            self.costs[idx].append(cost)
        if hcc is not None:
            self.hcc_sums[idx] += hcc
            self.hcc_cnts[idx] += 1

    def summarize(self) -> Tuple[List[float], List[float]]:
        costs = [round(float(median(bucket)), 2) if bucket else 0.0 for bucket in self.costs]
        hccs = [
            round(hcc_sum / hcc_cnt, 2) if hcc_cnt else 0.0
            for hcc_sum, hcc_cnt in zip(self.hcc_sums, self.hcc_cnts)
        ]
        return costs, hccs


class _CohortStats:
    """Single-pass slotted accumulator for cohort and state-level aggregate metrics."""

    __slots__ = (
        "count",
        "costs",
        "hcc_sum",
        "hcc_cnt",
        "risk_sum",
        "risk_cnt",
        "aqi_sum",
        "aqi_cnt",
        "copd_cnt",
        "zips",
    )

    def __init__(self, zips: Optional[Counter] = None):
        self.count = 0
        self.costs: List[float] = []
        self.hcc_sum = 0.0
        self.hcc_cnt = 0
        self.risk_sum = 0.0
        self.risk_cnt = 0
        self.aqi_sum = 0.0
        self.aqi_cnt = 0
        self.copd_cnt = 0
        self.zips: Optional[Counter] = zips

    @property
    def risk_sort_key(self) -> float:
        # -1.0 places missing-risk states after all [0.0, 1.0] scores in descending sort
        return (self.risk_sum / self.risk_cnt) if self.risk_cnt else -1.0

    def to_state_aggregate(self, state_key: Any, base_cost: float) -> Dict[str, Any]:
        med_cost = round(float(median(self.costs)), 2) if self.costs else 0.0
        avg_cost = (sum(self.costs) / len(self.costs)) if self.costs else None
        return {
            "state": state_key,
            "count": self.count,
            "avg_cost": avg_cost,
            "median_cost": med_cost,
            "mean_hcc": round(self.hcc_sum / self.hcc_cnt, 2) if self.hcc_cnt else 0.0,
            "mean_risk": round(self.risk_sum / self.risk_cnt, 2) if self.risk_cnt else 0.0,
            "mean_aqi": round(self.aqi_sum / self.aqi_cnt, 1) if self.aqi_cnt else 0.0,
            "copd_rate": round(self.copd_cnt / self.count, 3) if self.count else 0.0,
            "unpriced_gap": round(max(0.0, med_cost - base_cost), 2),
        }

    def to_summary(
        self,
        state_label: str,
        age_min: Optional[int],
        age_max: Optional[int],
        baselines: _Baselines,
    ) -> Dict[str, Any]:
        if self.count:
            median_cost = float(median(self.costs)) if self.costs else 0.0
            mean_hcc = (self.hcc_sum / self.hcc_cnt) if self.hcc_cnt else 0.0
            copd_prev = self.copd_cnt / self.count
            mean_risk = (self.risk_sum / self.risk_cnt) if self.risk_cnt else 0.0
            mean_aqi = (self.aqi_sum / self.aqi_cnt) if self.aqi_cnt else 0.0
            cost_delta = _pct_delta(median_cost, baselines.total_cost)
            hcc_delta = _pct_delta(mean_hcc, baselines.hcc_score)
            copd_delta = _pct_delta(copd_prev, baselines.copd_prevalence)
            risk_delta = _pct_delta(mean_risk, baselines.composite_risk)
            unpriced = round(max(0.0, median_cost - baselines.total_cost), 2)
            top_zips = [z for z, _ in self.zips.most_common(2)] if self.zips else []
        else:
            median_cost = mean_hcc = copd_prev = mean_risk = mean_aqi = 0.0
            cost_delta = hcc_delta = copd_delta = risk_delta = unpriced = 0.0
            top_zips = []

        return {
            "cohort_n": self.count,
            "state": state_label,
            "age_min": age_min,
            "age_max": age_max,
            "median_cost": round(median_cost, 2),
            "mean_hcc": round(mean_hcc, 2),
            "copd_prevalence": round(copd_prev, 3),
            "composite_risk": round(mean_risk, 2),
            "mean_aqi": round(mean_aqi, 1),
            "baseline_cost": baselines.total_cost,
            "baseline_hcc": baselines.hcc_score,
            "baseline_copd": baselines.copd_prevalence,
            "baseline_risk": baselines.composite_risk,
            "cost_delta_pct": cost_delta,
            "hcc_delta_pct": hcc_delta,
            "copd_delta_pct": copd_delta,
            "risk_delta_pct": risk_delta,
            "unpriced_liability": unpriced,
            "top_zips": top_zips,
        }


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

    def close(self) -> None:
        """Closes the underlying SQLite connection under lock."""
        with self._lock:
            self.conn.close()

    def __enter__(self) -> "MockDatabase":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def clone(self) -> "MockDatabase":
        """Returns an isolated in-memory copy via SQLite backup without reparsing JSON."""
        copy = MockDatabase.__new__(MockDatabase)
        copy.data_dir = self.data_dir
        copy._lock = threading.RLock()
        copy.conn = sqlite3.connect(":memory:", check_same_thread=False)
        copy.conn.row_factory = sqlite3.Row
        try:
            with self._lock:
                self.conn.backup(copy.conn)
        except Exception:
            copy.conn.close()
            raise
        return copy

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

            @functools.lru_cache(maxsize=32)
            def _encode_conditions(conds: Tuple[str, ...]) -> str:
                return json.dumps(conds)

            cur.executemany(
                "INSERT INTO members VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);",
                (
                    (
                        m["member_id"],
                        m["age"],
                        m["gender"],
                        m["state"],
                        m["state_fips"],
                        m["zip"],
                        _encode_conditions(tuple(m["chronic_conditions"])),
                        m["hcc_score"],
                        m["total_cost"],
                    )
                    for m in members
                ),
            )

            geo_list = self._load_json_dataset("synthetic_geo_pdi.json")
            cur.executemany(
                "INSERT INTO geo_pdi VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);",
                (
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
                ),
            )

            proxies = self._load_json_dataset("synthetic_proxies.json")
            cur.executemany(
                "INSERT INTO proxies VALUES (?, ?, ?, ?, ?);",
                (
                    (
                        p["zip"],
                        p["state"],
                        p["hcc_inefficiency_score"],
                        p["structural_barrier_risk"],
                        p["air_quality_proxy"],
                    )
                    for p in proxies
                ),
            )

            baseline_list = self._load_json_dataset("synthetic_baseline_stats.json")
            cur.executemany(
                "INSERT INTO baseline_stats VALUES (?, ?, ?, ?, ?, ?, ?);",
                (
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
                ),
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

    def fetch_rows(self, sql: str, params: Optional[Tuple] = None) -> Tuple[List[sqlite3.Row], List[str]]:
        """Executes SQL under lock and returns raw SQLite rows and column names."""
        with self._lock, contextlib.closing(self.conn.cursor()) as cur:
            cur.execute(sql, params or ())
            cols = [desc[0] for desc in cur.description] if cur.description else []
            rows = cur.fetchall()
        return rows, cols

    def fetch_tuples(self, sql: str, params: Optional[Tuple] = None) -> List[Tuple[Any, ...]]:
        """Executes SQL under lock and returns plain tuples to avoid sqlite3.Row lookup overhead."""
        with self._lock, contextlib.closing(self.conn.cursor()) as cur:
            cur.row_factory = None
            cur.execute(sql, params or ())
            return cur.fetchall()

    def execute_query(self, sql: str, params: Optional[Tuple] = None) -> Tuple[List[Dict[str, Any]], List[str], List[Any]]:
        """Executes safe SQL against V_combined and returns records, columns, and flattened values_array."""
        rows, cols = self.fetch_rows(sql, params)
        records = [dict(zip(cols, row)) for row in rows]
        values_array = [val for r in rows for val in r if val is not None]
        return records, cols, values_array

    def get_baseline_stats_dict(self) -> Dict[str, float]:
        """Returns baseline population statistics dictionary."""
        rows, _ = self.fetch_rows(
            "SELECT feature_name, population_value FROM baseline_stats WHERE cluster = 'ALL';"
        )
        return {r["feature_name"]: r["population_value"] for r in rows}

    def _resolved_baselines(self) -> _Baselines:
        """Returns baseline metrics populated with DEFAULT_BASELINE_STATS fallbacks."""
        baseline = self.get_baseline_stats_dict()
        return _Baselines(
            total_cost=float(baseline.get("total_cost", DEFAULT_BASELINE_STATS["total_cost"])),
            hcc_score=float(baseline.get("hcc_score", DEFAULT_BASELINE_STATS["hcc_score"])),
            copd_prevalence=float(baseline.get("copd_prevalence", DEFAULT_BASELINE_STATS["copd_prevalence"])),
            composite_risk=float(baseline.get("composite_risk", DEFAULT_BASELINE_STATS["composite_risk"])),
        )

    def get_top_zips_for_state(self, state: Optional[str], limit: int = 2) -> List[str]:
        """Returns top highest-risk ZIP codes for a given state from geo_pdi."""
        norm_state = normalize_state(state)
        if norm_state:
            rows, _ = self.fetch_rows(
                "SELECT zip FROM geo_pdi WHERE state = ? ORDER BY composite_environmental_risk DESC, zip ASC LIMIT ?;",
                (norm_state, limit),
            )
        else:
            rows, _ = self.fetch_rows(
                "SELECT zip FROM geo_pdi ORDER BY composite_environmental_risk DESC, zip ASC LIMIT ?;",
                (limit,),
            )
        return [r["zip"] for r in rows]

    @staticmethod
    def _build_cohort_where(
        state: Optional[str] = None,
        age_min: Optional[int] = None,
        age_max: Optional[int] = None,
        zips: Optional[List[str]] = None,
        condition: Optional[str] = None,
        min_risk: Optional[float] = None,
        min_aqi: Optional[float] = None,
    ) -> Tuple[str, List[Any]]:
        """Builds a parameterized WHERE clause and bound parameter list for cohort filtering."""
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
        return (" AND ".join(conditions) if conditions else "1=1"), params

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
        where_clause, params = MockDatabase._build_cohort_where(
            state=state,
            age_min=age_min,
            age_max=age_max,
            zips=zips,
            condition=condition,
            min_risk=min_risk,
            min_aqi=min_aqi,
        )
        order_clause = (
            f"\n            ORDER BY {_validate_order_by(order_by)}"
            if order_by is not None
            else ""
        )
        sql = f"""
            SELECT
                {_COHORT_SELECT_CLAUSE}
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
        """Aggregates cohort rows into the standard summary schema against population baseline.

        Accepts `dict` records, `sqlite3.Row` objects, or positional tuples matching
        `_COHORT_QUERY_COLUMNS` (as returned by `build_cohort_query()`).
        """
        norm_state = normalize_state(state)
        baselines = self._resolved_baselines()
        zips: Counter = Counter()
        stats = _CohortStats(zips=zips)
        if records:
            costs = stats.costs
            hcc_sum = risk_sum = aqi_sum = 0.0
            hcc_cnt = risk_cnt = aqi_cnt = copd_cnt = 0
            copd_cache: Dict[Optional[str], bool] = {}

            is_tuple = isinstance(records[0], tuple)
            expected_len = len(_COHORT_QUERY_COLUMNS)
            keys: Tuple[Any, ...] = _COHORT_TUPLE_KEYS if is_tuple else _COHORT_MAPPING_KEYS
            k_zip, k_chronic, k_hcc, k_cost, k_aqi, k_risk = keys

            for r in records:
                if is_tuple and (not isinstance(r, tuple) or len(r) != expected_len):
                    raise ValueError(
                        f"Tuple records must have {expected_len} columns matching build_cohort_query()"
                    )
                cost = r[k_cost]
                if cost is not None:
                    costs.append(cost)
                hcc = r[k_hcc]
                if hcc is not None:
                    hcc_sum += hcc
                    hcc_cnt += 1
                risk = r[k_risk]
                if risk is not None:
                    risk_sum += risk
                    risk_cnt += 1
                aqi = r[k_aqi]
                if aqi is not None:
                    aqi_sum += aqi
                    aqi_cnt += 1
                chronic = r[k_chronic]
                has_copd = copd_cache.get(chronic)
                if has_copd is None:
                    has_copd = "copd" in (chronic or "").lower()
                    copd_cache[chronic] = has_copd
                if has_copd:
                    copd_cnt += 1
                zip_code = r[k_zip]
                if zip_code:
                    zips[zip_code] += 1

            stats.count = len(records)
            stats.hcc_sum = hcc_sum
            stats.hcc_cnt = hcc_cnt
            stats.risk_sum = risk_sum
            stats.risk_cnt = risk_cnt
            stats.aqi_sum = aqi_sum
            stats.aqi_cnt = aqi_cnt
            stats.copd_cnt = copd_cnt

        summary = stats.to_summary(norm_state or "ALL", age_min, age_max, baselines)
        if not stats.count:
            summary["values_array"] = []
        elif values_array is not None:
            summary["values_array"] = values_array[:100]
        else:
            summary["values_array"] = _sample_non_null_values(records, 100)
        return summary

    def get_cohort_count(
        self,
        state: Optional[str] = None,
        age_min: Optional[int] = None,
        age_max: Optional[int] = None,
    ) -> int:
        """Returns matching member count directly from the indexed members table."""
        where_clause, params = self._build_cohort_where(
            state=state, age_min=age_min, age_max=age_max
        )
        rows = self.fetch_tuples(f"SELECT COUNT(*) FROM members WHERE {where_clause};", tuple(params))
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
        rows = self.fetch_tuples(sql, tuple(params))
        return self.summarize_cohort_records(rows, None, state, age_min, age_max)

    def _fetch_geo_and_members(
        self, members_sql: str
    ) -> Tuple[Dict[str, Tuple[Optional[float], Optional[float]]], List[Tuple[Any, ...]]]:
        """Reads geo_pdi risk/AQI lookup and member tuples atomically under lock."""
        with self._lock, contextlib.closing(self.conn.cursor()) as cur:
            cur.row_factory = None
            cur.execute("SELECT zip, composite_environmental_risk, aqi_pm25 FROM geo_pdi;")
            geo_map = {z: (risk, aqi) for z, risk, aqi in cur.fetchall()}
            cur.execute(members_sql)
            member_rows = cur.fetchall()
        return geo_map, member_rows

    def get_state_aggregates(self) -> List[Dict[str, Any]]:
        """Returns aggregated metrics for all states."""
        base_cost = self._resolved_baselines().total_cost
        geo_map, rows = self._fetch_geo_and_members(
            "SELECT state, total_cost, hcc_score, chronic_conditions, zip FROM members;"
        )
        st_buckets: Dict[Any, _CohortStats] = defaultdict(_CohortStats)
        copd_cache: Dict[Optional[str], bool] = {}

        for state, total_cost, hcc_score, chronic, zip_code in rows:
            bucket = st_buckets[state]
            bucket.count += 1
            if total_cost is not None:
                bucket.costs.append(total_cost)
            if hcc_score is not None:
                bucket.hcc_sum += hcc_score
                bucket.hcc_cnt += 1
            geo = geo_map.get(zip_code)
            if geo is not None:
                comp_risk, aqi_pm25 = geo
                if comp_risk is not None:
                    bucket.risk_sum += comp_risk
                    bucket.risk_cnt += 1
                if aqi_pm25 is not None:
                    bucket.aqi_sum += aqi_pm25
                    bucket.aqi_cnt += 1
            has_copd = copd_cache.get(chronic)
            if has_copd is None:
                has_copd = "copd" in (chronic or "").lower()
                copd_cache[chronic] = has_copd
            if has_copd:
                bucket.copd_cnt += 1

        ordered_states = sorted(
            st_buckets.items(), key=lambda item: item[1].risk_sort_key, reverse=True
        )
        return [bucket.to_state_aggregate(st_key, base_cost) for st_key, bucket in ordered_states]

    @staticmethod
    def _classify_conditions(chronic: Optional[str]) -> Tuple[int, bool]:
        """Returns (condition_bitmask, has_copd) for a chronic_conditions string."""
        cond_raw = (chronic or "").lower()
        has_copd = "copd" in cond_raw
        cond_mask = (
            (COND_BIT_COPD if has_copd else 0)
            | (COND_BIT_DIABETES if "diabetes" in cond_raw else 0)
            | (COND_BIT_HYPERTENSION if "hypertension" in cond_raw else 0)
        )
        return cond_mask, has_copd

    @staticmethod
    def _pack_compact_member(
        state_idx: Dict[str, int],
        state: Optional[str],
        age: Optional[int],
        cond_mask: int,
        total_cost: Optional[float],
        hcc_score: Optional[float],
        comp_risk: Optional[float],
        aqi_pm25: Optional[float],
        zip_code: Optional[str],
    ) -> List[Any]:
        """Packs a member record into the 8-element compact Canvas tuple layout."""
        return [
            state_idx.get(state, -1) if state is not None else -1,
            int(age) if age is not None else 0,
            cond_mask,
            round(total_cost, 2) if total_cost is not None else 0.0,
            round(hcc_score, 2) if hcc_score is not None else 0.0,
            round(comp_risk, 3) if comp_risk is not None else 0.0,
            round(aqi_pm25, 1) if aqi_pm25 is not None else 0.0,
            zip_code or "",
        ]

    def get_compact_members(self) -> Dict[str, Any]:
        """Returns compact member tuples for client-side Canvas filtering and chart updates."""
        geo_map, rows = self._fetch_geo_and_members(
            "SELECT state, age, chronic_conditions, total_cost, hcc_score, zip FROM members;"
        )
        states = sorted({r[0] for r in rows if r[0]})
        state_idx = {st: i for i, st in enumerate(states)}
        cond_cache: Dict[Optional[str], Tuple[int, bool]] = {}
        compact_rows: List[List[Any]] = []

        for state, age, chronic, total_cost, hcc_score, zip_code in rows:
            cond_entry = cond_cache.get(chronic)
            if cond_entry is None:
                cond_entry = self._classify_conditions(chronic)
                cond_cache[chronic] = cond_entry
            geo = geo_map.get(zip_code)
            comp_risk, aqi_pm25 = geo if geo is not None else (None, None)
            compact_rows.append(
                self._pack_compact_member(
                    state_idx, state, age, cond_entry[0], total_cost, hcc_score, comp_risk, aqi_pm25, zip_code
                )
            )
        return {"states": states, "rows": compact_rows}

    def get_canvas_snapshot(self) -> Dict[str, Any]:
        """Computes all Canvas context aggregates in a single members scan with in-memory geo lookup."""
        baselines = self._resolved_baselines()
        geo_map, rows = self._fetch_geo_and_members(
            "SELECT state, age, chronic_conditions, total_cost, hcc_score, zip FROM members;"
        )
        states = sorted({r[0] for r in rows if r[0]})
        state_idx = {st: i for i, st in enumerate(states)}

        compact_rows: List[List[Any]] = []
        all_stats = _CohortStats()
        fl_zips: Counter = Counter()
        fl_stats = _CohortStats(zips=fl_zips)
        st_buckets: Dict[Any, _CohortStats] = defaultdict(_CohortStats)
        age_costs_buckets: List[List[float]] = [[] for _ in AGE_BRACKETS]
        cond_cache: Dict[Optional[str], Tuple[int, bool]] = {}

        all_costs = all_stats.costs
        fl_costs = fl_stats.costs
        all_hcc_sum = all_risk_sum = all_aqi_sum = 0.0
        all_hcc_cnt = all_risk_cnt = all_aqi_cnt = all_copd_cnt = 0

        for state, age, chronic, total_cost, hcc_score, zip_code in rows:
            cond_entry = cond_cache.get(chronic)
            if cond_entry is None:
                cond_entry = self._classify_conditions(chronic)
                cond_cache[chronic] = cond_entry
            cond_mask, has_copd = cond_entry

            geo = geo_map.get(zip_code)
            if geo is not None:
                comp_risk, aqi_pm25 = geo
            else:
                comp_risk = aqi_pm25 = None

            compact_rows.append(
                self._pack_compact_member(
                    state_idx, state, age, cond_mask, total_cost, hcc_score, comp_risk, aqi_pm25, zip_code
                )
            )

            bucket = st_buckets[state]
            bucket.count += 1
            if total_cost is not None:
                all_costs.append(total_cost)
                bucket.costs.append(total_cost)
            if hcc_score is not None:
                all_hcc_sum += hcc_score
                all_hcc_cnt += 1
                bucket.hcc_sum += hcc_score
                bucket.hcc_cnt += 1
            if comp_risk is not None:
                all_risk_sum += comp_risk
                all_risk_cnt += 1
                bucket.risk_sum += comp_risk
                bucket.risk_cnt += 1
            if aqi_pm25 is not None:
                all_aqi_sum += aqi_pm25
                all_aqi_cnt += 1
                bucket.aqi_sum += aqi_pm25
                bucket.aqi_cnt += 1
            if has_copd:
                all_copd_cnt += 1
                bucket.copd_cnt += 1

            if age is not None:
                if _AGE_MIN_BOUND <= age <= _AGE_MAX_BOUND and total_cost is not None:
                    age_costs_buckets[bisect.bisect_left(_AGE_UPPER_BOUNDS, age)].append(total_cost)
                if 40 <= age <= 50 and state and (state == "FL" or state.upper() == "FL"):
                    fl_stats.count += 1
                    if total_cost is not None:
                        fl_costs.append(total_cost)
                    if hcc_score is not None:
                        fl_stats.hcc_sum += hcc_score
                        fl_stats.hcc_cnt += 1
                    if comp_risk is not None:
                        fl_stats.risk_sum += comp_risk
                        fl_stats.risk_cnt += 1
                    if aqi_pm25 is not None:
                        fl_stats.aqi_sum += aqi_pm25
                        fl_stats.aqi_cnt += 1
                    if has_copd:
                        fl_stats.copd_cnt += 1
                    if zip_code:
                        fl_zips[zip_code] += 1

        all_stats.count = len(rows)
        all_stats.hcc_sum = all_hcc_sum
        all_stats.hcc_cnt = all_hcc_cnt
        all_stats.risk_sum = all_risk_sum
        all_stats.risk_cnt = all_risk_cnt
        all_stats.aqi_sum = all_aqi_sum
        all_stats.aqi_cnt = all_aqi_cnt
        all_stats.copd_cnt = all_copd_cnt

        ordered_states = sorted(
            st_buckets.items(), key=lambda item: item[1].risk_sort_key, reverse=True
        )
        state_aggs = [
            bucket.to_state_aggregate(st_key, baselines.total_cost) for st_key, bucket in ordered_states
        ]
        all_summary = all_stats.to_summary("ALL", None, None, baselines)
        fl_summary = fl_stats.to_summary("FL", 40, 50, baselines)
        base_age_costs = [
            round(float(median(bucket)), 2) if bucket else 0.0
            for bucket in age_costs_buckets
        ]

        return {
            "baseline": {
                "total_cost": baselines.total_cost,
                "hcc_score": baselines.hcc_score,
                "copd_prevalence": baselines.copd_prevalence,
                "composite_risk": baselines.composite_risk,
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
        base_stats = _AgeBracketStats(num_brackets)
        cohort_stats = _AgeBracketStats(num_brackets) if st_filter else None

        rows = self.fetch_tuples(
            "SELECT UPPER(state), age, total_cost, hcc_score FROM members WHERE age BETWEEN ? AND ?;",
            (_AGE_MIN_BOUND, _AGE_MAX_BOUND),
        )
        for st_upper, age, cost, hcc in rows:
            idx = bisect.bisect_left(_AGE_UPPER_BOUNDS, age)
            base_stats.add(idx, cost, hcc)
            if cohort_stats is not None and st_upper == st_filter:
                cohort_stats.add(idx, cost, hcc)

        baseline_costs, baseline_hccs = base_stats.summarize()
        if cohort_stats is None:
            cohort_costs = list(baseline_costs)
            cohort_hccs = list(baseline_hccs)
        else:
            cohort_costs, cohort_hccs = cohort_stats.summarize()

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
