"""In-memory индекс MQTT-топиков по path для hot path on_message."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from threading import RLock
from typing import Dict, List, Optional, Set

from app.database import session_scope
from plugins.Mqtt.models.Mqtt import Topic


def parse_replace_name(s: Optional[str]) -> Dict[str, str]:
    """MQTT value → внутреннее значение (inbound). Битые пары пропускаются."""
    result: Dict[str, str] = {}
    if not s:
        return result
    for pair in str(s).split(","):
        pair = pair.strip()
        if not pair or "=" not in pair:
            continue
        key, value = pair.split("=", 1)
        key, value = key.strip(), value.strip()
        if key:
            result[key] = value
    return result


def parse_replace_value(s: Optional[str]) -> Dict[str, str]:
    """Внутреннее значение → MQTT value (outbound). Битые пары пропускаются."""
    result: Dict[str, str] = {}
    if not s:
        return result
    for pair in str(s).split(","):
        pair = pair.strip()
        if not pair or "=" not in pair:
            continue
        key, value = pair.split("=", 1)
        key, value = key.strip(), value.strip()
        if value:
            result[value] = key
    return result


@dataclass
class TopicSnapshot:
    id: int
    title: Optional[str]
    path: str
    path_write: Optional[str] = None
    linked_object: Optional[str] = None
    linked_property: Optional[str] = None
    linked_method: Optional[str] = None
    qos: int = 0
    retain: bool = False
    replace_list: Optional[str] = None
    replace_name_map: Dict[str, str] = field(default_factory=dict)
    replace_value_map: Dict[str, str] = field(default_factory=dict)
    readonly: bool = False
    only_new_value: bool = False
    ignore: bool = False
    update_period: int = 0
    expand_json: bool = False
    value: Optional[str] = None
    updated: Optional[datetime] = None


def snapshot_from_topic(topic: Topic) -> TopicSnapshot:
    replace_list = topic.replace_list
    return TopicSnapshot(
        id=int(topic.id),
        title=topic.title,
        path=(topic.path or "").strip(),
        path_write=(topic.path_write or "").strip() or None,
        linked_object=topic.linked_object,
        linked_property=topic.linked_property,
        linked_method=topic.linked_method,
        qos=int(topic.qos or 0),
        retain=bool(topic.retain),
        replace_list=replace_list,
        replace_name_map=parse_replace_name(replace_list),
        replace_value_map=parse_replace_value(replace_list),
        readonly=bool(topic.readonly),
        only_new_value=bool(topic.only_new_value),
        ignore=bool(getattr(topic, "ignore", False)),
        update_period=int(getattr(topic, "update_period", 0) or 0),
        expand_json=bool(getattr(topic, "expand_json", False)),
        value=topic.value,
        updated=topic.updated,
    )


class TopicCache:
    def __init__(self) -> None:
        self._lock = RLock()
        self._by_path: Dict[str, List[TopicSnapshot]] = {}
        self._by_id: Dict[int, TopicSnapshot] = {}
        self._write_paths: Set[str] = set()

    def invalidate(self) -> None:
        with self._lock:
            self._by_path.clear()
            self._by_id.clear()
            self._write_paths.clear()

    def reload_all(self) -> int:
        with session_scope() as session:
            rows = session.query(Topic).all()
            snapshots = [snapshot_from_topic(row) for row in rows if (row.path or "").strip()]
        with self._lock:
            self._by_path.clear()
            self._by_id.clear()
            self._write_paths.clear()
            for snap in snapshots:
                self._put_unlocked(snap)
        return len(snapshots)

    def get(self, path: str) -> List[TopicSnapshot]:
        key = (path or "").strip()
        if not key:
            return []
        with self._lock:
            return list(self._by_path.get(key, []))

    def get_path_descendants(self, parent_path: str) -> List[TopicSnapshot]:
        """Топики с path = parent/... (для fan-out полей JSON)."""
        prefix = (parent_path or "").strip().rstrip("/")
        if not prefix:
            return []
        needle = prefix + "/"
        with self._lock:
            result: List[TopicSnapshot] = []
            for path, bucket in self._by_path.items():
                if path.startswith(needle):
                    result.extend(bucket)
            return result

    def upsert(self, topic: Topic) -> None:
        snap = snapshot_from_topic(topic)
        if not snap.path:
            return
        with self._lock:
            self._remove_unlocked(snap.id)
            self._put_unlocked(snap)

    def remove(self, topic_id: int) -> None:
        with self._lock:
            self._remove_unlocked(int(topic_id))

    def update_value(
        self,
        topic_id: int,
        value: Optional[str],
        updated: Optional[datetime] = None,
    ) -> None:
        with self._lock:
            snap = self._by_id.get(int(topic_id))
            if snap is not None:
                snap.value = value
                if updated is not None:
                    snap.updated = updated

    def is_write_path(self, path: str) -> bool:
        key = (path or "").strip()
        if not key:
            return False
        with self._lock:
            return key in self._write_paths

    def all_paths(self) -> List[str]:
        with self._lock:
            return sorted(self._by_path.keys())

    def _put_unlocked(self, snap: TopicSnapshot) -> None:
        self._by_id[snap.id] = snap
        self._by_path.setdefault(snap.path, []).append(snap)
        if snap.path_write:
            self._write_paths.add(snap.path_write)

    def _remove_unlocked(self, topic_id: int) -> None:
        old = self._by_id.pop(topic_id, None)
        if old is None:
            return
        bucket = self._by_path.get(old.path)
        if bucket:
            self._by_path[old.path] = [s for s in bucket if s.id != topic_id]
            if not self._by_path[old.path]:
                del self._by_path[old.path]
        self._rebuild_write_paths_unlocked()

    def _rebuild_write_paths_unlocked(self) -> None:
        self._write_paths = {
            s.path_write for s in self._by_id.values() if s.path_write
        }
