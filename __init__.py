import time

from flask import redirect
from sqlalchemy import or_

from app.api import api
from app.core.lib.object import removeLinkFromObject, setLinkToObject
from app.core.main.BasePlugin import BasePlugin
from app.database import session_scope
from plugins.Mqtt.forms.SettingForms import SettingsForm
from plugins.Mqtt.forms.TopicForm import routeTopic
from plugins.Mqtt.models.Mqtt import Topic
from plugins.Mqtt.services import message_processor, mqtt_client
from plugins.Mqtt.services.topic_cache import TopicCache


class Mqtt(BasePlugin):

    def __init__(self, app):
        super().__init__(app, __name__)
        self.title = "Mqtt"
        self.version = 2.8
        self.description = """Mqtt protocol"""
        self.category = "Devices"
        self.actions = ["cycle", "search"]
        self._client = None
        self.topic_cache = TopicCache()
        self._connection_status = "disconnected"  # disconnected, connecting, connected, error
        self._reconnect_attempts = 0
        self._max_reconnect_attempts = mqtt_client.RECONNECT_MAX_ATTEMPTS
        self._reconnect_delay = mqtt_client.RECONNECT_BASE_DELAY
        self._last_reconnect_time = 0.0
        # Статистика трафика (с момента старта плагина)
        self._msg_rx = 0
        self._msg_tx = 0
        self._stats_started_at = time.time()

        from plugins.Mqtt.api import create_api_ns
        api_ns = create_api_ns()
        api.add_namespace(api_ns, path="/mqtt")

    def initialization(self):
        """Инициализация модуля MQTT с безопасным подключением."""
        self._ensure_schema()
        try:
            self.topic_cache.reload_all()
        except Exception as e:
            self.logger.error("MQTT topic cache init failed: %s", e, exc_info=True)
        try:
            mqtt_client.connect_mqtt(self)
        except Exception as e:
            self.logger.error("Error during MQTT initialization: %s", e, exc_info=True)
            mqtt_client.update_connection_status(
                self, "error", f"Initialization failed: {e}"
            )

    def _ensure_schema(self):
        """Индекс path и новые колонки на существующей таблице."""
        try:
            from sqlalchemy import text
            with session_scope() as session:
                session.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_mqtt_topics_path "
                        "ON mqtt_topics (path)"
                    )
                )
                for stmt in (
                    "ALTER TABLE mqtt_topics ADD COLUMN ignore BOOLEAN DEFAULT 0",
                    "ALTER TABLE mqtt_topics ADD COLUMN update_period INTEGER DEFAULT 0",
                    "ALTER TABLE mqtt_topics ADD COLUMN expand_json BOOLEAN DEFAULT 0",
                ):
                    try:
                        session.execute(text(stmt))
                    except Exception:
                        # колонка уже есть
                        pass
        except Exception as e:
            self.logger.debug("MQTT schema ensure skipped: %s", e)

    def admin(self, request):
        op = request.args.get("op", "")
        if op == "delete":
            topic_id = request.args.get("topic", "")
            from plugins.Mqtt.services.topic_service import delete_topic
            if topic_id:
                delete_topic(int(topic_id))
            return redirect("Mqtt")

        if op == "reconnect":
            mqtt_client.reset_and_reconnect(self)
            return redirect("Mqtt")

        result = ["topics.html"]
        if op == "add" or op == "edit":
            result = routeTopic(request)

        settings = SettingsForm()
        if request.method == "GET":
            settings.host.data = self.config.get("host", "")
            settings.port.data = self.config.get("port", 1883)
            settings.protocol.data = self.config.get("protocol", "3.1.1")
            settings.topic.data = self.config.get("topic", "")
            settings.login.data = self.config.get("login", "")
            settings.password.data = self.config.get("password", "")
            settings.auto_add.data = self.config.get("auto_add", False)
        else:
            if settings.validate_on_submit():
                self.config["host"] = settings.host.data
                self.config["port"] = settings.port.data
                self.config["protocol"] = settings.protocol.data
                self.config["topic"] = settings.topic.data
                self.config["login"] = settings.login.data
                self.config["password"] = settings.password.data
                self.config["auto_add"] = settings.auto_add.data
                self.saveConfig()
                mqtt_client.reset_and_reconnect(self)
                return redirect("Mqtt")

        if result[0] == "topics.html":
            q = (request.args.get("q") or "").strip()
            query = Topic.query
            if q:
                query = query.filter(
                    or_(
                        Topic.title.contains(q),
                        Topic.path.contains(q),
                        Topic.linked_object.contains(q),
                    )
                )
            # Без полной пагинации: при фильтре ограничиваем выборку
            topics = query.order_by(Topic.path).limit(5000).all() if q else query.all()

            content = {
                "form": settings,
                "topics": topics,
                "q": q,
            }
            result = ["topics.html", content]

        return self.render(result[0], result[1])

    def cyclic_task(self):
        """Циклическая задача для управления подключением и переподключением."""
        mqtt_client.handle_reconnect_cycle(self)

    def subscribe_topic(self, topic_path):
        return mqtt_client.subscribe_topic(self, topic_path)

    def subscribe_all_entity_topics(self):
        mqtt_client.subscribe_all_entity_topics(self)

    def mqttPublish(self, topic, value, qos=0, retain=False):
        return mqtt_client.mqtt_publish(self, topic, value, qos=qos, retain=retain)

    def changeLinkedProperty(self, obj, prop, val):
        try:
            with session_scope() as session:
                properties = (
                    session.query(Topic)
                    .filter(Topic.linked_object == obj, Topic.linked_property == prop)
                    .all()
                )
                if len(properties) == 0:
                    removeLinkFromObject(obj, prop, "Mqtt")
                    return
                for property in properties:
                    if property.readonly:
                        continue

                    new_value = val
                    if property.replace_list:
                        snap_list = self.topic_cache.get(property.path or "")
                        replace_map = None
                        for snap in snap_list:
                            if snap.id == property.id:
                                replace_map = snap.replace_value_map
                                break
                        new_value = message_processor.apply_outbound_replace(
                            self,
                            property.replace_list,
                            replace_map,
                            val,
                            property.path_write or property.path,
                        )
                        if new_value is None:
                            continue

                    topic = property.path
                    if property.path_write:
                        topic = property.path_write
                    self.mqttPublish(topic, new_value, property.qos, property.retain)
        except Exception as e:
            self.logger.error(
                "Error processing linked property %s.%s=%s: %s", obj, prop, val, e
            )

    def on_connect(self, client, userdata, flags, reason_code, properties=None):
        # MQTT 3 VERSION1: reason_code=rc; MQTT 5 VERSION1: + properties
        mqtt_client.on_connect(
            self, client, userdata, flags, reason_code, properties
        )

    def on_disconnect(self, client, userdata, reason_code, properties=None):
        mqtt_client.on_disconnect(
            self, client, userdata, reason_code, properties
        )

    def on_message(self, client, userdata, msg):
        mqtt_client.on_message(self, client, userdata, msg)

    def processMessage(self, path, payload):
        message_processor.process_message(self, path, payload)

    def parseReplaceName(self, s):
        from plugins.Mqtt.services.topic_cache import parse_replace_name
        return parse_replace_name(s)

    def parseReplaceValue(self, s):
        from plugins.Mqtt.services.topic_cache import parse_replace_value
        return parse_replace_value(s)

    def search(self, query: str) -> str:
        res = []
        topics = Topic.query.filter(
            or_(
                Topic.title.contains(query),
                Topic.path.contains(query),
                Topic.linked_object.contains(query),
                Topic.linked_property.contains(query),
                Topic.linked_method.contains(query),
            )
        ).all()
        for topic in topics:
            res.append(
                {
                    "url": f"Mqtt?op=edit&topic={topic.id}",
                    "title": f"{topic.title} ({topic.path})",
                    "tags": [{"name": "Mqtt", "color": "warning"}],
                }
            )
        return res

    def changeObject(self, event, object_name, property_name, method_name, new_value):
        with session_scope() as session:
            topics = (
                session.query(Topic)
                .filter(Topic.linked_object == object_name)
                .all()
            )
            for topic in topics:
                if new_value is None and property_name is None and method_name is None:
                    if topic.linked_property:
                        removeLinkFromObject(
                            topic.linked_object, topic.linked_property, "Mqtt"
                        )
                    topic.linked_object = None
                    topic.linked_property = None
                    topic.linked_method = None
                elif property_name is None and method_name is None:
                    old_prop = topic.linked_property
                    if old_prop:
                        removeLinkFromObject(object_name, old_prop, "Mqtt")
                    topic.linked_object = new_value
                    if old_prop and new_value:
                        setLinkToObject(new_value, old_prop, "Mqtt")
                elif property_name:
                    if (topic.linked_property or "") == property_name:
                        removeLinkFromObject(object_name, property_name, "Mqtt")
                        topic.linked_property = new_value
                        if new_value:
                            setLinkToObject(object_name, new_value, "Mqtt")
                elif method_name:
                    if (topic.linked_method or "") == method_name:
                        topic.linked_method = new_value

            session.commit()
            try:
                self.topic_cache.reload_all()
            except Exception as e:
                self.logger.error("MQTT cache reload after changeObject: %s", e)

    # --- MCP integration ---

    def mcp_capabilities(self):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_capabilities()

    def mcp_config_schema(self):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_config_schema()

    def mcp_entity_schema(self, collection: str):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_entity_schema(collection)

    def mcp_list_entities(
        self,
        collection: str,
        query: str = None,
        limit: int = 100,
        linked_object: str = None,
        has_binding: bool = None,
    ):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_list_entities(
            collection,
            query=query,
            limit=limit,
            linked_object=linked_object,
            has_binding=has_binding,
        )

    def mcp_get_entity(self, collection: str, entity_id):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_get_entity(collection, entity_id)

    def mcp_upsert_entity(self, collection: str, payload: dict, entity_id=None):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_upsert_entity(collection, payload, entity_id=entity_id)

    def mcp_delete_entity(self, collection: str, entity_id):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_delete_entity(collection, entity_id)

    def mcp_validate_entity_code(self, collection: str, code: str):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_validate_entity_code(collection, code)

    def mcp_run_entity_dry(self, collection: str, code: str, context: dict = None):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_run_entity_dry(collection, code, context=context)

    def mcp_invoke(self, operation: str, params: dict = None):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_invoke(operation, params or {})

    def mcp_entity_revision(self, collection: str, entity_id):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_entity_revision(collection, entity_id)

    def mcp_validate_entity(self, collection: str, payload: dict, entity_id=None):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_validate_entity(collection, payload, entity_id=entity_id)

    def mcp_tools(self):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_descriptors()[0]

    def mcp_resources(self):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_descriptors()[1]

    def mcp_prompts(self):
        from plugins.Mqtt import mcp_support
        return mcp_support.mcp_descriptors()[2]
