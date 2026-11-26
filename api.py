from flask import request, jsonify
from flask_restx import Namespace, Resource
from app.api.decorators import api_key_required
from app.authentication.handlers import handle_admin_required
from app.api.models import model_404, model_result
from plugins.Mqtt.models.Mqtt import Topic
from app.database import row2dict, session_scope
from app.core.main.PluginsHelper import plugins
from plugins.Mqtt.services import mqtt_client as mqtt_client_svc
from plugins.Mqtt.services.json_tree import walk_attach_json_trees

_api_ns = Namespace(name="MQTT", description="MQTT namespace", validate=True)

response_result = _api_ns.model("Result", model_result)
response_404 = _api_ns.model("Error", model_404)


def create_api_ns():
    return _api_ns


def get_mqtt_plugin():
    """Получить экземпляр плагина MQTT"""
    if "Mqtt" in plugins:
        return plugins["Mqtt"]["instance"]
    return None


def build_topic_tree(topics_data):
    """Дерево path; JSON разворачивается только при expand_json."""
    tree = {}
    topics_by_path = {}
    for topic_rec in topics_data:
        path = (topic_rec.path or "").strip()
        if not path:
            continue
        topic_dict = row2dict(topic_rec, timezone="UTC")
        topics_by_path[path] = topic_dict
        parts = path.split("/")
        current_level = tree
        for i, part in enumerate(parts):
            if part == "":
                part = "/"
            if part not in current_level:
                current_level[part] = {"children": {}}
            if i < len(parts) - 1:
                current_level = current_level[part]["children"]
            else:
                leaf = current_level[part]
                existing_children = leaf.get("children") or {}
                leaf.update(topic_dict)
                leaf["children"] = existing_children

    walk_attach_json_trees(tree, topics_by_path=topics_by_path)
    return tree


@_api_ns.route("/topics", endpoint="mtqq_topics")
class GetTopics(Resource):
    @api_key_required
    @handle_admin_required
    @_api_ns.doc(security="apikey")
    @_api_ns.response(200, "List tasks", response_result)
    def get(self):
        q = (request.args.get("q") or "").strip()
        with session_scope() as session:
            query = session.query(Topic)
            if q:
                query = query.filter(
                    (Topic.title.contains(q))
                    | (Topic.path.contains(q))
                    | (Topic.linked_object.contains(q))
                ).order_by(Topic.path).limit(5000)
            topics = query.all()
            topic_tree = build_topic_tree(topics)
            return jsonify(topic_tree)


@_api_ns.route("/topics/<int:topic_id>", endpoint="mqtt_topic_delete")
class DeleteTopic(Resource):
    @api_key_required
    @handle_admin_required
    @_api_ns.doc(security="apikey")
    @_api_ns.response(200, "Delete result", response_result)
    def delete(self, topic_id):
        """Удалить MQTT-топик по id."""
        from plugins.Mqtt.services.topic_service import delete_topic

        deleted = delete_topic(int(topic_id))
        if not deleted:
            return {"status": "error", "message": f"Topic not found: {topic_id}"}, 404
        return jsonify({"ok": True, "deleted": True, "topic_id": topic_id})


@_api_ns.route("/status", endpoint="mqtt_status")
class GetStatus(Resource):
    @api_key_required
    @handle_admin_required
    @_api_ns.doc(security="apikey")
    @_api_ns.response(200, "Connection status", response_result)
    def get(self):
        """Получить статус подключения MQTT"""
        plugin = get_mqtt_plugin()
        if plugin is None:
            return {"status": "error", "message": "MQTT plugin not found"}, 404

        is_connected = False
        if plugin._client is not None:
            try:
                is_connected = plugin._client.is_connected()
            except Exception:
                is_connected = False

        status_data = {
            "status": plugin._connection_status,
            "reconnect_attempts": plugin._reconnect_attempts,
            "is_connected": is_connected,
        }
        status_data.update(mqtt_client_svc.get_traffic_stats(plugin))

        return jsonify(status_data)


@_api_ns.route("/publish", endpoint="mqtt_publish")
class PublishMessage(Resource):
    @api_key_required
    @handle_admin_required
    @_api_ns.doc(security="apikey")
    @_api_ns.response(200, "Publish result", response_result)
    def post(self):
        """Publish a message to an MQTT topic."""
        plugin = get_mqtt_plugin()
        if plugin is None:
            return {"status": "error", "message": "MQTT plugin not found"}, 404

        data = request.get_json(silent=True) or {}
        value = data.get("value")
        if value is None:
            return {"status": "error", "message": "value is required"}, 400

        topic_path = str(data.get("path") or "").strip()
        topic_id = data.get("topic_id")
        qos = data.get("qos", 0)
        retain = bool(data.get("retain", False))

        if not topic_path and topic_id in (None, ""):
            return {"status": "error", "message": "path or topic_id is required"}, 400

        if not topic_path and topic_id is not None:
            with session_scope() as session:
                topic = session.query(Topic).filter(Topic.id == int(topic_id)).one_or_none()
                if topic is None:
                    return {"status": "error", "message": f"Topic not found: {topic_id}"}, 404
                topic_path = (topic.path_write or topic.path or "").strip()
                if qos == 0 and topic.qos is not None:
                    qos = topic.qos
                if not data.get("retain"):
                    retain = bool(topic.retain)
                if not topic_path:
                    return {"status": "error", "message": "Topic has no publish path"}, 400

        published = plugin.mqttPublish(topic_path, value, qos=qos, retain=retain)
        return jsonify({
            "ok": published,
            "published": published,
            "path": topic_path,
            "topic_id": topic_id,
        })
