"""
Mock NL2SQL & Cohort Resolver Engine for Population Health Skill.
Translates natural language questions into safe SQL against V_combined,
executes queries in SQLite, and computes delta percentages against baseline statistics.
"""

import re
from typing import Any, Dict, List, Optional, Tuple
from engines.mock_database import MockDatabase, get_database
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
AMBIGUOUS_LOWERCASE_CODES = {"oh", "co"}


def _normalize_state_param(state: Optional[str]) -> Optional[str]:
    if not isinstance(state, str):
        return None
    cleaned = state.strip().upper()
    if not cleaned or cleaned == "ALL":
        return None
    return cleaned


class MockNL2SQLEngine:
    """NL2SQL Cohort resolution engine with safe query execution against V_combined."""

    def __init__(self, db: Optional[MockDatabase] = None):
        self.db = db if db is not None else get_database()

    def parse_intent_to_cohort_params(self, natural_language_query: str) -> Dict[str, Any]:
        """Extracts cohort filters (state, age range, condition, risk) from natural language."""
        q = natural_language_query.lower()
        params: Dict[str, Any] = {
            "state": None,
            "age_min": None,
            "age_max": None,
            "condition": None,
            "high_pollution_only": False
        }

        # Pass 1: Match full state names case-insensitively first (avoids "Oh, ... Vermont" -> OH)
        for name, code in FULL_STATE_NAMES.items():
            if re.search(r"\b" + re.escape(name) + r"\b", q):
                params["state"] = code
                break

        # Pass 2: Match exact uppercase 2-letter state codes on original query text
        if not params["state"]:
            for code in ALL_STATE_CODES:
                if re.search(r"\b" + code + r"\b", natural_language_query):
                    params["state"] = code
                    break

        # Pass 3: Match lowercase 2-letter codes when unambiguous or preceded by location context
        if not params["state"]:
            prep_match = re.search(
                r"\b(?:in|from|for|state)\s+(" + "|".join(c.lower() for c in ALL_STATE_CODES) + r")\b",
                q,
            )
            if prep_match:
                params["state"] = prep_match.group(1).upper()
            else:
                for code in ALL_STATE_CODES:
                    lc = code.lower()
                    if lc in AMBIGUOUS_LOWERCASE_CODES:
                        continue
                    if re.search(r"\b" + lc + r"\b", q):
                        params["state"] = code
                        break

        # Age range extraction
        age_match = re.search(r"(?:age|aged|ages)\s*(?:between\s*)?(\d{1,2})\s*(?:-|to|and)\s*(\d{1,2})", q)
        if age_match:
            params["age_min"] = int(age_match.group(1))
            params["age_max"] = int(age_match.group(2))
        elif "40-50" in q or "40 to 50" in q or "forties" in q:
            params["age_min"] = 40
            params["age_max"] = 50
        elif "65+" in q or "over 65" in q or "senior" in q:
            params["age_min"] = 65
            params["age_max"] = 85

        # Condition extraction
        if "copd" in q or "respiratory" in q:
            params["condition"] = "copd"
        elif "diabetes" in q:
            params["condition"] = "diabetes"
        elif "hypertension" in q or "blood pressure" in q:
            params["condition"] = "hypertension"

        # Pollution / hot spot flag
        if any(w in q for w in ["pollution", "hot spot", "hotspot", "high risk", "unpriced", "aqi"]):
            params["high_pollution_only"] = True

        # Default fallback for demo only when neither state nor age was detected
        if not params["state"] and params["age_min"] is None:
            params["state"] = "FL"
            params["age_min"] = 40
            params["age_max"] = 50

        return params

    def build_sql_query(self, params: Dict[str, Any]) -> Tuple[str, List[Any]]:
        """Constructs parameterized SQL against V_combined."""
        where_clauses = []
        sql_params: List[Any] = []

        norm_state = _normalize_state_param(params.get("state"))
        if norm_state:
            where_clauses.append("UPPER(state) = ?")
            sql_params.append(norm_state)

        if params.get("age_min") is not None:
            where_clauses.append("age >= ?")
            sql_params.append(params["age_min"])

        if params.get("age_max") is not None:
            where_clauses.append("age <= ?")
            sql_params.append(params["age_max"])

        if params.get("condition"):
            where_clauses.append("LOWER(chronic_conditions) LIKE ?")
            sql_params.append(f"%{str(params['condition']).strip().lower()}%")

        if params.get("high_pollution_only"):
            where_clauses.append("composite_environmental_risk >= ?")
            sql_params.append(0.70)

        where_stmt = " AND ".join(where_clauses) if where_clauses else "1=1"
        sql = f"""
            SELECT 
                member_id, age, gender, state, zip, chronic_conditions,
                hcc_score, total_cost, aqi_pm25, pollen_upi,
                composite_environmental_risk, hcc_inefficiency_score
            FROM V_combined
            WHERE {where_stmt}
            ORDER BY total_cost DESC;
        """
        return sql, sql_params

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
        else:
            params = {
                "state": _normalize_state_param(state) or "FL",
                "age_min": age_min if age_min is not None else 40,
                "age_max": age_max if age_max is not None else 50,
                "condition": None,
                "high_pollution_only": False
            }

        # Override with explicit kwargs if passed
        if state is not None:
            params["state"] = _normalize_state_param(state)
        else:
            params["state"] = _normalize_state_param(params.get("state"))
        if age_min is not None:
            params["age_min"] = age_min
        if age_max is not None:
            params["age_max"] = age_max

        sql, sql_params = self.build_sql_query(params)
        records, _, values_array = self.db.execute_query(sql, tuple(sql_params))

        summary = self.db.get_cohort_summary(
            state=params.get("state"),
            age_min=params.get("age_min"),
            age_max=params.get("age_max"),
            condition=params.get("condition"),
            min_risk=0.70 if params.get("high_pollution_only") else None,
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
        top_zips = summary.get("top_zips") or (self.db.get_top_zips_for_state(st, limit=2) if st != "ALL" else [])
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


# Singleton instance
_NL2SQL_INSTANCE: Optional[MockNL2SQLEngine] = None

def get_nl2sql_engine() -> MockNL2SQLEngine:
    """Returns or creates the shared MockNL2SQLEngine instance."""
    global _NL2SQL_INSTANCE
    if _NL2SQL_INSTANCE is None:
        _NL2SQL_INSTANCE = MockNL2SQLEngine()
    return _NL2SQL_INSTANCE
