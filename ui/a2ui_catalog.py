"""
A2UI v0.8 BasicCatalog Component Definitions & Message Builders.
Strictly conforms to A2UI v0.8 Schema & BasicCatalog components:
- Column, Row, Card, Text, Button, Image, Icon, Divider, List
- Permitted BasicCatalog Icon names: "payment", "favorite", "check", "warning", "analytics"
- Pure ASCII data values for seamless ADK web preview & harness compatibility
"""

import json
from typing import Any, Dict, List, Optional, Tuple

PERMITTED_ICONS = frozenset({"payment", "favorite", "check", "warning", "analytics"})


def format_age_parts(age_min: Optional[int], age_max: Optional[int]) -> Tuple[str, str, str]:
    """Returns (cohort_id_suffix, age_range_str, display_label) consistently for any age bounds."""
    if age_min is not None and age_max is not None:
        return f"{age_min}_{age_max}", f"{age_min}-{age_max}", f"Age {age_min}-{age_max}"
    if age_min is not None:
        return f"{age_min}_plus", f"{age_min}+", f"Age {age_min}+"
    if age_max is not None:
        return f"upto_{age_max}", f"<={age_max}", f"Age <={age_max}"
    return "ALL", "ALL", "All Ages"


def begin_rendering(surface_id: str, root_id: str) -> Dict[str, Any]:
    """Generates beginRendering directive."""
    return {
        "beginRendering": {
            "surfaceId": surface_id,
            "root": root_id
        }
    }


def surface_update(surface_id: str, components: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Generates surfaceUpdate directive containing component definitions."""
    return {
        "surfaceUpdate": {
            "surfaceId": surface_id,
            "components": components
        }
    }


def data_model_update(surface_id: str, path: str = "/", contents: Optional[List[Any]] = None) -> Dict[str, Any]:
    """Generates dataModelUpdate directive."""
    return {
        "dataModelUpdate": {
            "surfaceId": surface_id,
            "path": path,
            "contents": contents if contents is not None else []
        }
    }


def build_surface(
    surface_id: str,
    root_id: str,
    components: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Wraps component definitions into the standard 3-message A2UI v0.8 surface envelope."""
    return [
        begin_rendering(surface_id, root_id),
        surface_update(surface_id, components),
        data_model_update(surface_id, path="/", contents=[]),
    ]


def make_text(
    comp_id: str,
    text: Optional[str] = None,
    path: Optional[str] = None,
    usage_hint: str = "body"
) -> Dict[str, Any]:
    """Builds a Text component with literalString or data binding path."""
    if text is not None:
        text_prop: Dict[str, Any] = {"literalString": str(text)}
    elif path is not None:
        text_prop = {"path": str(path)}
    else:
        text_prop = {"literalString": ""}

    return {
        "id": comp_id,
        "component": {
            "Text": {
                "text": text_prop,
                "usageHint": usage_hint
            }
        }
    }


def make_column(
    comp_id: str,
    children_ids: List[str],
    alignment: str = "start"
) -> Dict[str, Any]:
    """Builds a Column layout component."""
    return {
        "id": comp_id,
        "component": {
            "Column": {
                "children": {
                    "explicitList": children_ids
                },
                "alignment": alignment
            }
        }
    }


def make_row(
    comp_id: str,
    children_ids: List[str],
    distribution: str = "start",
    alignment: str = "center"
) -> Dict[str, Any]:
    """Builds a Row layout component."""
    return {
        "id": comp_id,
        "component": {
            "Row": {
                "children": {
                    "explicitList": children_ids
                },
                "distribution": distribution,
                "alignment": alignment
            }
        }
    }


def make_card(
    comp_id: str,
    child_id: str,
    elevation: int = 1
) -> Dict[str, Any]:
    """Builds a Card container component."""
    return {
        "id": comp_id,
        "component": {
            "Card": {
                "child": child_id,
                "elevation": elevation
            }
        }
    }


def _encode_action_value(value: Any) -> Dict[str, Any]:
    """Encodes an A2UI action context value (checks bool before int/float since bool subclasses int)."""
    if isinstance(value, bool):
        return {"literalBoolean": value}
    if isinstance(value, (int, float)):
        return {"literalNumber": value}
    if isinstance(value, (list, dict)):
        return {"literalString": json.dumps(value)}
    return {"literalString": str(value)}


def make_button(
    comp_id: str,
    child_id: str,
    action_name: str,
    action_context: Optional[Dict[str, Any]] = None,
    primary: bool = False
) -> Dict[str, Any]:
    """Builds a Button component with action handler and context."""
    ctx_list = (
        [{"key": k, "value": _encode_action_value(v)} for k, v in action_context.items()]
        if action_context
        else []
    )
    return {
        "id": comp_id,
        "component": {
            "Button": {
                "child": child_id,
                "primary": primary,
                "action": {
                    "name": action_name,
                    "context": ctx_list
                }
            }
        }
    }


def make_labeled_button(
    comp_id: str,
    text_id: str,
    label: str,
    action_name: str,
    action_context: Optional[Dict[str, Any]] = None,
    primary: bool = False,
) -> List[Dict[str, Any]]:
    """Builds a Button component paired with its Text label component."""
    return [
        make_button(comp_id, text_id, action_name=action_name, action_context=action_context, primary=primary),
        make_text(text_id, label, usage_hint="body"),
    ]


def make_stat_tile(
    col_id: str,
    lbl_id: str,
    val_id: str,
    label: str,
    value: str,
    value_usage_hint: str = "h3",
) -> List[Dict[str, Any]]:
    """Builds a 3-component caption/value metric column tile."""
    return [
        make_column(col_id, [lbl_id, val_id]),
        make_text(lbl_id, label, usage_hint="caption"),
        make_text(val_id, value, usage_hint=value_usage_hint),
    ]


def make_image(
    comp_id: str,
    url: str,
    alt_text: str = "",
    fit: str = "contain",
    usage_hint: str = "largeFeature"
) -> Dict[str, Any]:
    """Builds an Image component."""
    return {
        "id": comp_id,
        "component": {
            "Image": {
                "url": {"literalString": url},
                "altText": {"literalString": alt_text},
                "fit": fit,
                "usageHint": usage_hint
            }
        }
    }


def make_icon(
    comp_id: str,
    icon_name: str = "analytics"
) -> Dict[str, Any]:
    """Builds an Icon component. Permitted: 'payment', 'favorite', 'check', 'warning', 'analytics'."""
    valid_icon = icon_name if icon_name in PERMITTED_ICONS else "analytics"
    return {
        "id": comp_id,
        "component": {
            "Icon": {
                "icon": {"literalString": valid_icon}
            }
        }
    }


def make_divider(comp_id: str) -> Dict[str, Any]:
    """Builds a visual Divider component."""
    return {
        "id": comp_id,
        "component": {
            "Divider": {}
        }
    }


def make_list_template(
    comp_id: str,
    item_template_id: str,
    data_binding_path: str = "/items"
) -> Dict[str, Any]:
    """Builds a data-bound List component."""
    return {
        "id": comp_id,
        "component": {
            "List": {
                "children": {
                    "template": {
                        "componentId": item_template_id,
                        "dataBinding": data_binding_path
                    }
                }
            }
        }
    }


def format_a2ui_payload(messages: List[Dict[str, Any]]) -> str:
    """Formats an array of A2UI messages wrapped in <a2ui-json> tags."""
    json_str = json.dumps(messages, indent=2, ensure_ascii=True, allow_nan=False)
    return f"<a2ui-json>\n{json_str}\n</a2ui-json>"
