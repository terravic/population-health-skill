"""
Mock NL2SQL & Cohort Resolver Engine for Population Health Skill.
Translates natural language questions into safe SQL against V_combined,
executes queries in SQLite, and computes delta percentages against baseline statistics.
"""

import functools
import re
from typing import Any, Dict, List, Optional, Tuple
from engines.mock_database import MockDatabase, get_database, normalize_state
from ui.a2ui_catalog import format_a2ui_payload
from ui.templates_cohort import get_cohort_comparison_surface

FULL_STATE_NAMES: Dict[str, str] = {
    "florida": "FL",
    "california": "CA",
    "texas": "TX",
    "ohio": "OH",
    "new york": "NY",
    "georgia": "GA",
    "north carolina": "NC",
    "arizona": "AZ",
    "michigan": "MI",
    "vermont": "VT",
    "pennsylvania": "PA",
    "illinois": "IL",
    "new hampshire": "NH",
    "minnesota": "MN",
    "colorado": "CO",
}

ALL_STATE_CODES: Tuple[str, ...] = tuple(FULL_STATE_NAMES.values())
AMBIGUOUS_LOWERCASE_CODES = frozenset({"oh", "co"})

_FULL_STATE_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = tuple(
    (re.compile(r"\b" + re.escape(name) + r"\b"), code)
    for name, code in FULL_STATE_NAMES.items()
)
_UPPER_CODE_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = tuple(
    (re.compile(r"\b" + code + r"\b"), code) for code in ALL_STATE_CODES
)
_PREP_CODE_RE = re.compile(
    r"\b(?:in|from|for|state)\s+(" + "|".join(c.lower() for c in ALL_STATE_CODES) + r")\b"
)
_LOWER_CODE_PATTERNS: Tuple[Tuple[re.Pattern, str], ...] = tuple(
    (re.compile(r"\b" + code.lower() + r"\b"), code)
    for code in ALL_STATE_CODES
    if code.lower() not in AMBIGUOUS_LOWERCASE_CODES
)
_AGE_RANGE_RE = re.compile(r"(?:age|aged|ages)\s*(?:between\s*)?(\d{1,2})\s*(?:-|to|and)\s*(\d{1,2})")
_POLLUTION_KEYWORDS = ("pollution", "hot spot", "hotspot", "high risk", "unpriced", "aqi")


def _extract_state(raw_query: str, lower_query: str) -> Optional[str]:
    # Pass 1: Match full state names case-insensitively first (avoids "Oh, ... Vermont" -> OH)
    for pattern, code in _FULL_STATE_PATTERNS:
        if pattern.search(lower_query):
            return code

    # Pass 2: Match exact uppercase 2-letter state codes on original query text
    for pattern, code in _UPPER_CODE_PATTERNS:
        if pattern.search(raw_query):
            return code

    # Pass 3: Match lowercase 2-letter codes when preceded by location context or unambiguous
    prep_match = _PREP_CODE_RE.search(lower_query)
    if prep_match:
        return prep_match.group(1).upper()

    for pattern, code in _LOWER_CODE_PATTERNS:
        if pattern.search(lower_query):
            return code

    return None


def _extract_age_range(lower_query: str) -> Tuple[Optional[int], Optional[int]]:
    age_match = _AGE_RANGE_RE.search(lower_query)
    if age_match:
        return int(age_match.group(1)), int(age_match.group(2))
    if "40-50" in lower_query or "40 to 50" in lower_query or "forties" in lower_query:
        return 40, 50
    if "65+" in lower_query or "over 65" in lower_query or "senior" in lower_query:
        return 65, 85
    return None, None


def _extract_condition(lower_query: str) -> Optional[str]:
    if "copd" in lower_query or "respiratory" in lower_query:
        return "copd"
    if "diabetes" in lower_query:
        return "diabetes"
    if "hypertension" in lower_query or "blood pressure" in lower_query:
        return "hypertension"
    return None


class MockNL2SQLEngine:
    """NL2SQL Cohort resolution engine with safe query execution against V_combined."""

    def __init__(self, db: Optional[MockDatabase] = None):
        self.db = db if db is not None else get_database()

    def parse_intent_to_cohort_params(self, natural_language_query: str) -> Dict[str, Any]:
        """Extracts cohort filters (state, age range, condition, risk) from natural language."""
        q = natural_language_query.lower()
        state = _extract_state(natural_language_query, q)
        age_min, age_max = _extract_age_range(q)
        condition = _extract_condition(q)
        high_pollution_only = any(w in q for w in _POLLUTION_KEYWORDS)

        # Default fallback for demo only when neither state nor age was detected
        if not state and age_min is None:
            state = "FL"
            age_min = 40
            age_max = 50

        return {
            "state": state,
            "age_min": age_min,
            "age_max": age_max,
            "condition": condition,
            "high_pollution_only": high_pollution_only,
        }

    def build_sql_query(self, params: Dict[str, Any]) -> Tuple[str, List[Any]]:
        """Constructs parameterized SQL against V_combined."""
        return self.db.build_cohort_query(
            state=params.get("state"),
            age_min=params.get("age_min"),
            age_max=params.get("age_max"),
            condition=params.get("condition"),
            min_risk=0.70 if params.get("high_pollution_only") else None,
            order_by="total_cost DESC",
        )

    def resolve_cohort(
        self,
        query_or_params: Optional[str] = None,
        state: Optional[str] = None,
        age_min: Optional[int] = None,
        age_max: Optional[int] = None
    ) -> Dict[str, Any]:
        """Resolves cohort, executes SQL, computes deltas, and formats Surface 2 A2UI payload."""
        if isinstance(query_or_params, str):
            params = self.parse_intent_to_cohort_params(query_or_params)
            resolved_state = normalize_state(state) if state is not None else normalize_state(params.get("state"))
            if age_min is not None:
                params["age_min"] = age_min
            if age_max is not None:
                params["age_max"] = age_max
            params["state"] = resolved_state
        else:
            params = {
                "state": normalize_state(state) if state is not None else "FL",
                "age_min": age_min if age_min is not None else 40,
                "age_max": age_max if age_max is not None else 50,
                "condition": None,
                "high_pollution_only": False,
            }

        sql, sql_params = self.build_sql_query(params)
        records, _, values_array = self.db.execute_query(sql, tuple(sql_params))
        summary = self.db.summarize_cohort_records(
            records,
            values_array,
            state=params.get("state"),
            age_min=params.get("age_min"),
            age_max=params.get("age_max"),
        )

        st = params.get("state") or "ALL"
        age_min_val = params.get("age_min")
        age_max_val = params.get("age_max")
        if age_min_val is not None and age_max_val is not None:
            age_label = f"Age {age_min_val}-{age_max_val}"
        elif age_min_val is not None:
            age_label = f"Age {age_min_val}+"
        else:
            age_label = "All Ages"

        title = f"{st} Cohort ({age_label})"
        top_zips = summary.get("top_zips")
        if not top_zips and st != "ALL":
            top_zips = self.db.get_top_zips_for_state(st, limit=2)
        zips_str = ", ".join(top_zips) if top_zips else "All ZIPs"

        a2ui_messages = get_cohort_comparison_surface(
            cohort_title=title,
            cohort_zips=zips_str,
            cohort_n=summary["cohort_n"],
            cohort_cost=summary["median_cost"],
            baseline_cost=summary["baseline_cost"],
            cohort_hcc=summary["mean_hcc"],
            baseline_hcc=summary["baseline_hcc"],
            cohort_copd=summary["copd_prevalence"],
            baseline_copd=summary["baseline_copd"],
            cohort_risk=summary["composite_risk"],
            baseline_risk=summary["baseline_risk"],
            state=st,
            age_min=age_min_val,
            age_max=age_max_val
        )

        return {
            "query_parsed": params,
            "generated_sql": sql.strip(),
            "summary": summary,
            "total_records_matched": len(records),
            "values_array": values_array,
            "a2ui_messages": a2ui_messages,
            "a2ui_payload": format_a2ui_payload(a2ui_messages)
        }


@functools.lru_cache(maxsize=1)
def get_nl2sql_engine() -> MockNL2SQLEngine:
    """Returns or creates the shared MockNL2SQLEngine instance."""
    return MockNL2SQLEngine()
