"""Подключение, подписки и публикация MQTT для плагина Mqtt."""

from __future__ import annotations

import time
from typing import Any

import paho.mqtt.client as mqtt

from app.core.lib.common import CategoryNotify, addNotify
from app.core.utilities.mqtt_errors import describe_mqtt_connect, describe_mqtt_disconnect
from app.database import session_scope
from plugins.Mqtt.models.Mqtt import Topic
from plugins.Mqtt.services import message_processor

# Параметры reconnect
RECONNECT_BASE_DELAY = 5.0
RECONNECT_MAX_DELAY = 60.0
RECONNECT_MAX_ATTEMPTS = 5
RECONNECT_COOLDOWN = 300.0  # 5 минут после исчерпания попыток
CONNECTING_TIMEOUT = 30.0  # секунд без on_connect


def get_mqtt_protocol(plugin: Any):
    """Константа версии протокола paho-mqtt из конфигурации."""
    version = plugin.config.get("protocol", "3.1.1")
    protocol_map = {
        "3.1": mqtt.MQTTv31,
        "3.1.1": mqtt.MQTTv311,
        "5.0": mqtt.MQTTv5,
    }
    return protocol_map.get(version, mqtt.MQTTv311)


def record_rx(plugin: Any) -> None:
    """Учесть входящее сообщение."""
    plugin._msg_rx = int(getattr(plugin, "_msg_rx", 0) or 0) + 1


def record_tx(plugin: Any) -> None:
    """Учесть исходящее сообщение."""
    plugin._msg_tx = int(getattr(plugin, "_msg_tx", 0) or 0) + 1


def get_traffic_stats(plugin: Any) -> dict:
    """Счётчики и средняя скорость сообщений с момента старта."""
    started = float(getattr(plugin, "_stats_started_at", 0) or 0)
    if started <= 0:
        started = time.time()
        plugin._stats_started_at = started
    elapsed = max(time.time() - started, 1.0)
    rx = int(getattr(plugin, "_msg_rx", 0) or 0)
    tx = int(getattr(plugin, "_msg_tx", 0) or 0)
    return {
        "messages_received": rx,
        "messages_sent": tx,
        "rx_rate": round(rx / elapsed, 2),
        "tx_rate": round(tx / elapsed, 2),
        "avg_rate": round((rx + tx) / elapsed, 2),
        "uptime_sec": int(elapsed),
    }


def update_connection_status(plugin: Any, status: str, error_message=None) -> None:
    """Обновить статус подключения и отправить через WebSocket."""
    plugin._connection_status = status
    status_data = {
        "status": status,
        "error": error_message,
        "reconnect_attempts": plugin._reconnect_attempts,
    }
    status_data.update(get_traffic_stats(plugin))
    plugin.sendDataToWebsocket("connectionStatus", status_data)
    plugin.logger.info(
        "MQTT connection status: %s%s",
        status,
        f" - {error_message}" if error_message else "",
    )


def _stop_client(plugin: Any) -> None:
    client = plugin._client
    if client is None:
        return
    try:
        client.loop_stop()
    except Exception as e:
        plugin.logger.debug("MQTT loop_stop: %s", e)
    try:
        client.disconnect()
    except Exception as e:
        plugin.logger.debug("MQTT disconnect: %s", e)
    plugin._client = None


def connect_mqtt(plugin: Any) -> bool:
    """Безопасное подключение к MQTT брокеру без блокирующих sleep."""
    try:
        host = plugin.config.get("host", "").strip()
        if not host:
            update_connection_status(plugin, "disconnected", "Host not configured")
            return False

        if plugin._client is not None:
            try:
                if plugin._client.is_connected():
                    return True
            except Exception as e:
                plugin.logger.debug("MQTT is_connected check: %s", e)
            _stop_client(plugin)

        update_connection_status(plugin, "connecting")
        plugin._last_reconnect_time = time.time()

        plugin._client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION1,
            protocol=get_mqtt_protocol(plugin),
        )
        plugin._client.on_connect = plugin.on_connect
        plugin._client.on_disconnect = plugin.on_disconnect
        plugin._client.on_message = plugin.on_message

        login = plugin.config.get("login", "").strip()
        password = plugin.config.get("password", "").strip()
        if login and password:
            plugin._client.username_pw_set(login, password)

        port = plugin.config.get("port", 1883)
        if not isinstance(port, int):
            try:
                port = int(port)
            except (TypeError, ValueError):
                port = 1883

        plugin._client.connect(host, port, keepalive=60)
        plugin._client.loop_start()
        # Статус connected/error придёт из on_connect
        return True

    except Exception as e:
        error_msg = f"Connection error: {e}"
        plugin.logger.error(error_msg, exc_info=True)
        update_connection_status(plugin, "error", error_msg)
        _stop_client(plugin)
        return False


def disconnect_mqtt(plugin: Any) -> None:
    """Отключиться от брокера."""
    _stop_client(plugin)
    update_connection_status(plugin, "disconnected")


def reset_and_reconnect(plugin: Any) -> bool:
    """Сбросить счётчик попыток и переподключиться (admin/op)."""
    _stop_client(plugin)
    plugin._reconnect_attempts = 0
    plugin._last_reconnect_time = 0
    plugin._reconnect_delay = RECONNECT_BASE_DELAY
    return connect_mqtt(plugin)


def current_reconnect_delay(plugin: Any) -> float:
    """Текущая задержка с exponential backoff."""
    attempt = max(plugin._reconnect_attempts, 1)
    delay = RECONNECT_BASE_DELAY * (2 ** (attempt - 1))
    return min(delay, RECONNECT_MAX_DELAY)


def handle_reconnect_cycle(plugin: Any) -> None:
    """Одна итерация cyclic_task: проверка связи и переподключение."""
    if plugin.event.is_set():
        disconnect_mqtt(plugin)
        return

    is_connected = False
    if plugin._client is not None:
        try:
            is_connected = plugin._client.is_connected()
        except Exception:
            is_connected = False

    if is_connected and plugin._connection_status in ("connected", "connecting"):
        plugin.event.wait(1.0)
        return

    # connecting без is_connected — ждём callback; при таймауте сбрасываем клиент
    if plugin._connection_status == "connecting" and plugin._client is not None:
        if time.time() - plugin._last_reconnect_time < CONNECTING_TIMEOUT:
            plugin.event.wait(1.0)
            return
        plugin.logger.warning("MQTT connecting timeout, stopping client")
        _stop_client(plugin)
        update_connection_status(plugin, "error", "Connection timeout")

    current_time = time.time()
    delay = getattr(plugin, "_reconnect_delay", RECONNECT_BASE_DELAY)

    if plugin._reconnect_attempts >= RECONNECT_MAX_ATTEMPTS:
        if plugin._connection_status != "error":
            update_connection_status(plugin, "error", "Max reconnect attempts reached")
        # Cooldown 5 минут, затем новая серия
        if current_time - plugin._last_reconnect_time >= RECONNECT_COOLDOWN:
            plugin.logger.info("MQTT reconnect cooldown elapsed, resetting attempts")
            plugin._reconnect_attempts = 0
            plugin._reconnect_delay = RECONNECT_BASE_DELAY
        else:
            plugin.event.wait(1.0)
            return

    if current_time - plugin._last_reconnect_time < delay:
        plugin.event.wait(1.0)
        return

    plugin._reconnect_attempts += 1
    plugin._last_reconnect_time = current_time
    plugin._reconnect_delay = current_reconnect_delay(plugin)
    plugin.logger.info(
        "Attempting to reconnect MQTT (attempt %s/%s, next delay %.0fs)",
        plugin._reconnect_attempts,
        RECONNECT_MAX_ATTEMPTS,
        plugin._reconnect_delay,
    )
    connect_mqtt(plugin)
    plugin.event.wait(1.0)


def subscribe_topic(plugin: Any, topic_path: str) -> bool:
    """Подписка на один топик при активном подключении."""
    path = str(topic_path or "").strip()
    if not path or plugin._client is None:
        return False
    try:
        if not plugin._client.is_connected():
            return False
        result = plugin._client.subscribe(path)
        if result[0] == mqtt.MQTT_ERR_SUCCESS:
            plugin.logger.info("Subscribed to topic: %s", path)
            return True
        plugin.logger.error("Failed to subscribe to %s: error code %s", path, result[0])
        return False
    except Exception as e:
        plugin.logger.error("Error subscribing to %s: %s", path, e)
        return False


def _mqtt_topic_matches(pattern: str, topic: str) -> bool:
    """Проверка покрытия topic pattern'ом MQTT (# / +)."""
    pattern = (pattern or "").strip()
    topic = (topic or "").strip()
    if not pattern or not topic:
        return False
    if pattern == topic:
        return True
    p_parts = pattern.split("/")
    t_parts = topic.split("/")
    i = 0
    while i < len(p_parts):
        if i >= len(t_parts):
            return False
        part = p_parts[i]
        if part == "#":
            return i == len(p_parts) - 1
        if part != "+" and part != t_parts[i]:
            return False
        i += 1
    return i == len(t_parts)


def _config_topic_patterns(plugin: Any) -> list:
    raw = plugin.config.get("topic", "") or ""
    return [t.strip() for t in str(raw).split(",") if t.strip()]


def path_covered_by_config(plugin: Any, topic_path: str) -> bool:
    """True, если path уже покрыт wildcard/точным pattern из настроек."""
    path = str(topic_path or "").strip()
    if not path:
        return False
    for pattern in _config_topic_patterns(plugin):
        if _mqtt_topic_matches(pattern, path):
            return True
    return False


def subscribe_all_entity_topics(plugin: Any) -> None:
    """Подписаться на entity path, не покрытые config wildcards (без double-delivery)."""
    cache = getattr(plugin, "topic_cache", None)
    if cache is not None:
        paths = cache.all_paths()
    else:
        with session_scope() as session:
            paths = sorted(
                {
                    (row.path or "").strip()
                    for row in session.query(Topic).all()
                    if (row.path or "").strip()
                }
            )
    for path in paths:
        if path_covered_by_config(plugin, path):
            plugin.logger.debug(
                "Skip entity subscribe %s: covered by config topic pattern", path
            )
            continue
        subscribe_topic(plugin, path)


def mqtt_publish(plugin: Any, topic: str, value, qos: int = 0, retain: bool = False) -> bool:
    """Публикация с проверкой подключения."""
    if plugin._client is None or not plugin._client.is_connected():
        plugin.logger.warning("Cannot publish to %s: MQTT client not connected", topic)
        return False
    try:
        text = str(value)
        preview = text if len(text) <= 80 else text[:80] + "…"
        plugin.logger.debug("Pubs: %s (%d bytes) %s", topic, len(text), preview)
        result = plugin._client.publish(topic, text, qos=qos, retain=retain)
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            plugin.logger.error(
                "Failed to publish to %s: error code %s", topic, result.rc
            )
            return False
        record_tx(plugin)
        return True
    except Exception as e:
        plugin.logger.error("Error publishing to %s: %s", topic, e, exc_info=True)
        return False


def _reason_to_rc(reason) -> int:
    """Нормализовать reason_code/rc из paho (MQTT 3/5, API v1/v2) в int."""
    if reason is None:
        return 0
    if isinstance(reason, int):
        return reason
    # ReasonCode / enum-like
    value = getattr(reason, "value", None)
    if isinstance(value, int):
        return value
    try:
        return int(reason)
    except (TypeError, ValueError):
        return 1 if reason else 0


def on_connect(plugin: Any, client, userdata, flags, reason_code, properties=None) -> None:
    """Обработчик подключения (MQTT 3: rc; MQTT 5 VERSION1: reason + properties)."""
    rc = _reason_to_rc(reason_code)
    if rc == 0:
        plugin.logger.info("Connected to MQTT broker successfully")
        plugin._reconnect_attempts = 0
        plugin._reconnect_delay = RECONNECT_BASE_DELAY
        update_connection_status(plugin, "connected")

        try:
            plugin.topic_cache.reload_all()
        except Exception as e:
            plugin.logger.error("MQTT topic cache reload failed: %s", e, exc_info=True)

        topic_config = plugin.config.get("topic", "").strip()
        if topic_config:
            for topic in [t.strip() for t in topic_config.split(",") if t.strip()]:
                subscribe_topic(plugin, topic)
        subscribe_all_entity_topics(plugin)
    else:
        error_msg = describe_mqtt_connect(rc)
        plugin.logger.error("MQTT connection failed: %s", error_msg)
        update_connection_status(plugin, "error", error_msg)


def on_disconnect(plugin: Any, client, userdata, reason_code, properties=None) -> None:
    """Обработчик отключения (MQTT 3: rc; MQTT 5: reason + properties)."""
    rc = _reason_to_rc(reason_code)
    msg = describe_mqtt_disconnect(rc)
    if rc == 0:
        plugin.logger.info(msg)
        update_connection_status(plugin, "disconnected")
    else:
        plugin.logger.warning("MQTT %s", msg)
        addNotify("Disconnect MQTT", msg, CategoryNotify.Error, plugin.name)
        update_connection_status(plugin, "disconnected", msg)


def on_message(plugin: Any, client, userdata, msg) -> None:
    """Входящее сообщение → message_processor."""
    payload = msg.payload or b""
    record_rx(plugin)
    plugin.logger.debug("Subs: %s (%d bytes)", msg.topic, len(payload))
    try:
        if message_processor.should_ignore_incoming(msg.topic, plugin):
            return
        if not payload:
            return
        message_processor.process_message(plugin, msg.topic, payload)
    except Exception as e:
        plugin.logger.error("Error processing message: %s", e, exc_info=True)
