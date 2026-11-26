"""MQTT topic persistence and property-link synchronization."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from app.core.lib.plugin_binding import remove_property_link, sync_property_link
from app.database import db, get_now_to_utc
from plugins.Mqtt.models.Mqtt import Topic

PLUGIN_NAME = "Mqtt"

_TOPIC_FIELDS = (
    "title",
    "path",
    "path_write",
    "linked_object",
    "linked_property",
    "linked_method",
    "qos",
    "retain",
    "replace_list",
    "readonly",
    "only_new_value",
    "ignore",
    "update_period",
    "expand_json",
    "value",
)


def topic_to_dict(topic: Topic) -> Dict[str, Any]:
    return {
        "id": topic.id,
        "title": topic.title,
        "path": topic.path,
        "path_write": topic.path_write,
        "linked_object": topic.linked_object,
        "linked_property": topic.linked_property,
        "linked_method": topic.linked_method,
        "qos": topic.qos,
        "retain": bool(topic.retain),
        "replace_list": topic.replace_list,
        "readonly": bool(topic.readonly),
        "only_new_value": bool(topic.only_new_value),
        "ignore": bool(getattr(topic, "ignore", False)),
        "update_period": int(getattr(topic, "update_period", 0) or 0),
        "expand_json": bool(getattr(topic, "expand_json", False)),
        "value": topic.value,
        "updated": topic.updated.isoformat(sep=" ", timespec="seconds") if topic.updated else None,
    }


def apply_payload(topic: Topic, payload: Dict[str, Any]) -> None:
    for field in _TOPIC_FIELDS:
        if field not in payload:
            continue
        value = payload[field]
        if field == "update_period":
            try:
                value = max(0, int(value or 0))
            except (TypeError, ValueError):
                value = 0
        elif field in ("ignore", "expand_json"):
            value = bool(value)
        setattr(topic, field, value)
    topic.updated = get_now_to_utc()


def find_topic_by_path(path: Optional[str], exclude_id: Optional[int] = None) -> Optional[Topic]:
    topic_path = str(path or "").strip()
    if not topic_path:
        return None
    query = Topic.query.filter(Topic.path == topic_path)
    if exclude_id is not None:
        query = query.filter(Topic.id != int(exclude_id))
    return query.order_by(Topic.id).first()


def save_topic(payload: Dict[str, Any], entity_id: Optional[int] = None) -> Tuple[Topic, Optional[str]]:
    old_object = None
    old_property = None
    topic = None

    if entity_id not in (None, ""):
        topic = Topic.query.get(int(entity_id))
        if topic is None:
            raise ValueError(f"Topic not found: {entity_id}")
        old_object = topic.linked_object
        old_property = topic.linked_property
        apply_payload(topic, payload)
    else:
        path = str(payload.get("path") or "").strip()
        topic = find_topic_by_path(path)
        if topic is None:
            topic = Topic()
            apply_payload(topic, payload)
            db.session.add(topic)
        else:
            old_object = topic.linked_object
            old_property = topic.linked_property
            apply_payload(topic, payload)

    if not topic.path:
        raise ValueError("path is required")

    db.session.flush()

    linked_property = (topic.linked_property or "").strip()
    if linked_property:
        ok, err = sync_property_link(
            PLUGIN_NAME,
            topic.linked_object,
            topic.linked_property,
            old_object=old_object,
            old_property=old_property,
        )
        if not ok:
            db.session.rollback()
            raise ValueError(err or "Failed to sync property link")
    elif old_property:
        remove_property_link(PLUGIN_NAME, old_object, old_property)

    db.session.commit()
    db.session.refresh(topic)
    _sync_plugin_topic(topic, removed_id=None)
    return topic, None


def _get_plugin_instance():
    try:
        from app.core.main.PluginsHelper import plugins
        return plugins.get(PLUGIN_NAME, {}).get("instance")
    except Exception:
        return None


def _sync_plugin_topic(topic: Topic, removed_id: Optional[int] = None) -> None:
    """Обновить кэш и подписку после CRUD."""
    instance = _get_plugin_instance()
    if instance is None:
        return
    cache = getattr(instance, "topic_cache", None)
    try:
        if removed_id is not None and cache is not None:
            cache.remove(removed_id)
        elif topic is not None and cache is not None:
            cache.upsert(topic)
    except Exception:
        pass
    topic_path = str((topic.path if topic is not None else "") or "").strip()
    if topic_path and hasattr(instance, "subscribe_topic"):
        try:
            from plugins.Mqtt.services import mqtt_client
            if mqtt_client.path_covered_by_config(instance, topic_path):
                return
            instance.subscribe_topic(topic_path)
        except Exception:
            pass


def delete_topic(entity_id: int) -> bool:
    topic = Topic.query.get(entity_id)
    if topic is None:
        return False
    topic_id = int(topic.id)
    if topic.linked_property:
        remove_property_link(PLUGIN_NAME, topic.linked_object, topic.linked_property)
    db.session.delete(topic)
    db.session.commit()
    _sync_plugin_topic(None, removed_id=topic_id)
    return True
