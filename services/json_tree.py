"""Разворот JSON value топика в дочерние узлы дерева админки."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, Optional

# Лимиты, чтобы bridge/definitions не подвешивал UI
MAX_JSON_TREE_BYTES = 50000
MAX_JSON_TREE_DEPTH = 5
MAX_JSON_TREE_KEYS = 200

_OVERLAY_KEYS = (
    "id",
    "title",
    "linked_object",
    "linked_property",
    "linked_method",
    "only_new_value",
    "ignore",
    "update_period",
    "readonly",
    "replace_list",
    "path",
    "path_write",
    "qos",
    "retain",
    "updated",
    "expand_json",
)


def value_to_display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return str(value)


def try_parse_json(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    text = str(raw).strip()
    if not text or text[0] not in "{[":
        return None
    if len(text) > MAX_JSON_TREE_BYTES:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError, json.JSONDecodeError):
        return None


def extract_json_field(raw: Any, dotted_path: str) -> Optional[str]:
    """Достать поле из JSON по dot-path (power, update.state); None если нет."""
    parsed = try_parse_json(raw)
    if parsed is None:
        return None
    cur: Any = parsed
    parts = [p for p in str(dotted_path or "").split(".") if p != ""]
    if not parts:
        return None
    for part in parts:
        if isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        elif isinstance(cur, list):
            if not part.isdigit():
                return None
            idx = int(part)
            if idx < 0 or idx >= len(cur):
                return None
            cur = cur[idx]
        else:
            return None
    return value_to_display(cur)


def synthetic_topic_path(parent_path: Optional[str], json_path: Optional[str]) -> str:
    """MQTT path для JSON-поля: parent + '/' + json_path с точками → слэши."""
    parent = str(parent_path or "").strip().rstrip("/")
    jp = str(json_path or "").strip().replace(".", "/")
    if not parent:
        return jp
    if not jp:
        return parent
    return f"{parent}/{jp}"


def _normalize_updated(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    return value


def overlay_topic_fields(virtual: dict, topic_data: dict) -> None:
    """
    Наложить поля реального Topic на узел.
    JSON value виртуального узла сохраняем для отображения, если у Topic value пустой.
    При наличии id узел перестаёт быть «виртуальным» для UI.
    """
    if not isinstance(virtual, dict) or not isinstance(topic_data, dict):
        return
    json_value = virtual.get("value")
    for key in _OVERLAY_KEYS:
        if key not in topic_data or topic_data[key] is None:
            continue
        val = topic_data[key]
        if key == "updated":
            val = _normalize_updated(val)
        virtual[key] = val
    topic_value = topic_data.get("value")
    if topic_value not in (None, ""):
        virtual["value"] = topic_value
    elif json_value is not None:
        virtual["value"] = json_value
    if virtual.get("id"):
        virtual["json_virtual"] = False


def build_json_children(
    obj: Any,
    *,
    depth: int = 0,
    path_prefix: str = "",
    parent_mqtt_path: str = "",
) -> Dict[str, dict]:
    """Построить children из dict/list. Скаляры — листья с value."""
    if depth >= MAX_JSON_TREE_DEPTH:
        return {}
    children: Dict[str, dict] = {}

    if isinstance(obj, dict):
        items = list(obj.items())[:MAX_JSON_TREE_KEYS]
        for key, val in items:
            key_str = str(key)
            jp = f"{path_prefix}.{key_str}" if path_prefix else key_str
            node: dict = {
                "json_virtual": True,
                "json_path": jp,
                "path": synthetic_topic_path(parent_mqtt_path, jp),
                "children": {},
            }
            if isinstance(val, dict):
                nested = build_json_children(
                    val,
                    depth=depth + 1,
                    path_prefix=jp,
                    parent_mqtt_path=parent_mqtt_path,
                )
                node["children"] = nested
                node["value"] = value_to_display(val) if not nested else None
            elif isinstance(val, list):
                nested = build_json_children(
                    val,
                    depth=depth + 1,
                    path_prefix=jp,
                    parent_mqtt_path=parent_mqtt_path,
                )
                node["children"] = nested
                node["value"] = value_to_display(val) if not nested else None
            else:
                node["value"] = value_to_display(val)
            children[key_str] = node
        return children

    if isinstance(obj, list):
        for idx, val in enumerate(obj[:MAX_JSON_TREE_KEYS]):
            key_str = str(idx)
            jp = f"{path_prefix}.{key_str}" if path_prefix else key_str
            node = {
                "json_virtual": True,
                "json_path": jp,
                "path": synthetic_topic_path(parent_mqtt_path, jp),
                "children": {},
            }
            if isinstance(val, (dict, list)):
                nested = build_json_children(
                    val,
                    depth=depth + 1,
                    path_prefix=jp,
                    parent_mqtt_path=parent_mqtt_path,
                )
                node["children"] = nested
                node["value"] = value_to_display(val) if not nested else None
            else:
                node["value"] = value_to_display(val)
            children[key_str] = node
        return children

    return children


def merge_json_with_existing(json_children: Dict[str, dict], existing: Dict[str, dict]) -> None:
    """Слить path-children (реальные Topic) с виртуальными JSON-узлами."""
    if not isinstance(json_children, dict) or not isinstance(existing, dict):
        return
    for key, exist_child in list(existing.items()):
        if not isinstance(exist_child, dict) or exist_child.get("json_virtual"):
            continue
        if key not in json_children:
            json_children[key] = exist_child
            continue
        virt = json_children[key]
        if not isinstance(virt, dict):
            json_children[key] = exist_child
            continue
        if exist_child.get("id"):
            overlay_topic_fields(virt, exist_child)
        exist_kids = exist_child.get("children") or {}
        virt_kids = virt.get("children")
        if virt_kids is None:
            virt["children"] = {}
            virt_kids = virt["children"]
        if exist_kids:
            for ek, ev in exist_kids.items():
                if ek not in virt_kids:
                    virt_kids[ek] = ev
            merge_json_with_existing(virt_kids, exist_kids)


def overlay_virtuals_by_path(node_map: Dict[str, dict], topics_by_path: Dict[str, dict]) -> None:
    """Наложить Topic из индекса path → dict на виртуальные JSON-узлы."""
    if not isinstance(node_map, dict) or not topics_by_path:
        return
    for node in node_map.values():
        if not isinstance(node, dict):
            continue
        path = str(node.get("path") or "").strip()
        if node.get("json_virtual") and path and path in topics_by_path:
            topic = topics_by_path[path]
            if topic is not node and topic.get("id"):
                overlay_topic_fields(node, topic)
        kids = node.get("children")
        if isinstance(kids, dict) and kids:
            overlay_virtuals_by_path(kids, topics_by_path)


def attach_json_tree_to_leaf(
    leaf: dict,
    topics_by_path: Optional[Dict[str, dict]] = None,
) -> None:
    """Добавить children из JSON value листа, если expand_json=True."""
    if not isinstance(leaf, dict):
        return
    if leaf.get("ignore"):
        return
    if not leaf.get("expand_json"):
        return

    existing = leaf.get("children")
    if existing is None:
        leaf["children"] = {}
        existing = leaf["children"]

    parsed = try_parse_json(leaf.get("value"))
    if parsed is None:
        return

    parent_mqtt_path = str(leaf.get("path") or "").strip()
    json_children = build_json_children(parsed, parent_mqtt_path=parent_mqtt_path)
    merge_json_with_existing(json_children, existing if isinstance(existing, dict) else {})
    if topics_by_path:
        overlay_virtuals_by_path(json_children, topics_by_path)
    leaf["children"] = json_children
    leaf["json_expanded"] = True


def walk_attach_json_trees(
    node_map: Dict[str, dict],
    topics_by_path: Optional[Dict[str, dict]] = None,
) -> None:
    """Рекурсивно развернуть JSON только на топиках с expand_json."""
    if not isinstance(node_map, dict):
        return
    for node in node_map.values():
        if not isinstance(node, dict):
            continue
        children = node.get("children")
        if isinstance(children, dict) and children:
            walk_attach_json_trees(children, topics_by_path=topics_by_path)
        if node.get("value") and not node.get("json_virtual") and node.get("expand_json"):
            attach_json_tree_to_leaf(node, topics_by_path=topics_by_path)
