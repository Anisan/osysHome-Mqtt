"""Обработка входящих MQTT-сообщений через кэш топиков."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, List, Optional, Tuple

from app.core.lib.object import callMethodThread, setPropertyThread, updatePropertyThread
from app.database import get_now_to_utc, row2dict, session_scope
from plugins.Mqtt.models.Mqtt import Topic
from plugins.Mqtt.services.json_tree import extract_json_field
from plugins.Mqtt.services.topic_cache import parse_replace_name, parse_replace_value

if TYPE_CHECKING:
    from plugins.Mqtt.services.topic_cache import TopicSnapshot


def should_ignore_incoming(path: str, plugin: Any) -> bool:
    """Не обрабатывать входящие на /set и известные path_write."""
    topic_path = (path or "").strip()
    if not topic_path:
        return True
    if topic_path.endswith("/set"):
        return True
    cache = getattr(plugin, "topic_cache", None)
    if cache is not None and cache.is_write_path(topic_path):
        return True
    return False


def apply_outbound_replace(
    plugin: Any,
    replace_list: Optional[str],
    replace_map: Optional[dict],
    value: Any,
    topic_path: str = "",
) -> Optional[str]:
    """Свойство → MQTT: ищем value справа в replace_list, публикуем ключ слева.

    Возвращает None, если пары нет — публикацию нужно пропустить.
    """
    mapping = replace_map if replace_map is not None else parse_replace_value(replace_list)
    key = "" if value is None else str(value)
    if key not in mapping:
        plugin.logger.warning(
            "MQTT replace_list outbound: no value %r for topic %s, skipping",
            key,
            topic_path,
        )
        return None
    return mapping[key]


def _period_elapsed(snap: "TopicSnapshot", now) -> bool:
    period = int(snap.update_period or 0)
    if period <= 0 or snap.updated is None:
        return True
    try:
        delta = (now - snap.updated).total_seconds()
    except Exception:
        return True
    return delta >= period


def _linked_value(snap: "TopicSnapshot", raw_value: Any) -> Optional[Any]:
    """Значение для linked property/method с учётом replace_list; None = skip."""
    if not snap.replace_list:
        return raw_value
    replace_map = snap.replace_name_map or parse_replace_name(snap.replace_list)
    if raw_value not in replace_map:
        return None
    return replace_map[raw_value]


def _prepare_value(
    plugin: Any,
    snap: "TopicSnapshot",
    new_value: Any,
    now,
) -> Optional[Tuple["TopicSnapshot", Any, Any, Any]]:
    """replace_list / only_new / period → (snap, store_raw, old_raw, linked_value) или None.

    В Topic.value пишется реально полученный payload; replace — только для линка.
    """
    linked_value = _linked_value(snap, new_value)
    if snap.replace_list and linked_value is None:
        plugin.logger.warning(
            "MQTT replace_list: no key %r for topic %s, skipping",
            new_value,
            snap.path,
        )
        return None

    if snap.only_new_value and snap.value == new_value:
        return None
    if not _period_elapsed(snap, now):
        return None
    return (snap, new_value, snap.value, linked_value)


def _dispatch_links(
    plugin: Any,
    snap: "TopicSnapshot",
    linked_value: Any,
    old_value: Any,
    is_binary: bool,
    payload: bytes,
) -> None:
    if not snap.linked_object:
        return
    if is_binary:
        if snap.linked_method:
            callMethodThread(
                snap.linked_object + "." + snap.linked_method,
                {
                    "VALUE": payload,
                    "NEW_VALUE": payload,
                    "TITLE": snap.title,
                },
                plugin.name,
            )
        return
    if snap.linked_method:
        old_linked = _linked_value(snap, old_value)
        if old_linked is None:
            old_linked = old_value
        callMethodThread(
            snap.linked_object + "." + snap.linked_method,
            {
                "VALUE": linked_value,
                "NEW_VALUE": linked_value,
                "OLD_VALUE": old_linked,
                "TITLE": snap.title,
            },
            plugin.name,
        )
    if snap.linked_property:
        target = snap.linked_object + "." + snap.linked_property
        if snap.only_new_value:
            updatePropertyThread(target, linked_value, plugin.name)
        else:
            setPropertyThread(target, linked_value, plugin.name)


def process_message(plugin: Any, path: str, payload: bytes) -> None:
    """Обработать входящее сообщение: кэш → БД при изменении → объекты.

    Точное совпадение path + fan-out: дочерние Topic path=parent/field
    получают поле из JSON родителя (без колонки json_path).
    """
    topic_path = (path or "").strip()
    if not topic_path or not payload:
        return

    cache = plugin.topic_cache
    snapshots = cache.get(topic_path)
    descendants = cache.get_path_descendants(topic_path)

    if not snapshots and not descendants:
        if not plugin.config.get("auto_add", False):
            return
        with session_scope() as session:
            item = Topic()
            item.path = topic_path
            item.title = topic_path
            session.add(item)
            session.commit()
            session.refresh(item)
            cache.upsert(item)
            snapshots = cache.get(topic_path)
        if not snapshots:
            return

    try:
        decoded = payload.decode("utf-8")
        binary = False
    except UnicodeDecodeError:
        decoded = "Binary data not saved"
        binary = True

    active = [s for s in snapshots if not s.ignore]
    active_desc = [] if binary else [s for s in descendants if not s.ignore]

    if binary:
        has_link = any(
            s.linked_object and (s.linked_method or s.linked_property) for s in active
        )
        if not has_link and not active_desc:
            need_seed = any(s.value != decoded for s in active)
            if not need_seed:
                return

    now = get_now_to_utc()
    updates: List[Tuple["TopicSnapshot", Any, Any, Any]] = []
    seen_ids = set()

    for snap in active:
        prepared = _prepare_value(plugin, snap, decoded, now)
        if prepared is None:
            continue
        updates.append(prepared)
        seen_ids.add(snap.id)

    if active_desc and not binary:
        parent_prefix = topic_path.rstrip("/") + "/"
        for snap in active_desc:
            if snap.id in seen_ids:
                continue
            if not snap.path.startswith(parent_prefix):
                continue
            rel = snap.path[len(parent_prefix):]
            if not rel:
                continue
            dotted = rel.replace("/", ".")
            extracted = extract_json_field(decoded, dotted)
            if extracted is None:
                continue
            prepared = _prepare_value(plugin, snap, extracted, now)
            if prepared is None:
                continue
            updates.append(prepared)
            seen_ids.add(snap.id)

    if not updates:
        return

    ws_payloads = []
    with session_scope() as session:
        for snap, store_value, old_value, linked_value in updates:
            row = session.query(Topic).filter(Topic.id == snap.id).one_or_none()
            if row is None:
                cache.remove(snap.id)
                continue
            row.value = store_value
            row.updated = now
            cache.update_value(snap.id, store_value, updated=now)
            ws_payloads.append(
                (snap, linked_value, old_value, binary, row2dict(row, timezone="UTC"))
            )
        session.commit()

    for snap, linked_value, old_value, is_binary, data in ws_payloads:
        plugin.sendDataToWebsocket("updateTopic", data)
        _dispatch_links(plugin, snap, linked_value, old_value, is_binary, payload)
