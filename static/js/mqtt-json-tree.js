/**
 * Разворот JSON value в children дерева MQTT (зеркало plugins/Mqtt/services/json_tree.py).
 */
(function (global) {
  var MAX_BYTES = 50000;
  var MAX_DEPTH = 5;
  var MAX_KEYS = 200;
  var OVERLAY_KEYS = [
    'id', 'title', 'linked_object', 'linked_property', 'linked_method',
    'only_new_value', 'ignore', 'update_period', 'readonly', 'replace_list',
    'path', 'path_write', 'qos', 'retain', 'updated', 'expand_json'
  ];

  function valueToDisplay(value) {
    if (value === null || value === undefined) return '';
    if (typeof value === 'boolean') return value ? 'true' : 'false';
    if (typeof value === 'object') {
      try {
        return JSON.stringify(value);
      } catch (e) {
        return String(value);
      }
    }
    return String(value);
  }

  function tryParseJson(raw) {
    if (raw === null || raw === undefined) return null;
    if (typeof raw === 'object') return raw;
    var text = String(raw).trim();
    if (!text || (text.charAt(0) !== '{' && text.charAt(0) !== '[')) return null;
    if (text.length > MAX_BYTES) return null;
    try {
      return JSON.parse(text);
    } catch (e) {
      return null;
    }
  }

  function syntheticTopicPath(parentPath, jsonPath) {
    var parent = String(parentPath || '').replace(/\/+$/, '');
    var jp = String(jsonPath || '').replace(/\./g, '/');
    if (!parent) return jp;
    if (!jp) return parent;
    return parent + '/' + jp;
  }

  function overlayTopicFields(virtual, topicData) {
    if (!virtual || !topicData) return;
    var jsonValue = virtual.value;
    OVERLAY_KEYS.forEach(function (k) {
      if (topicData[k] !== undefined && topicData[k] !== null) {
        virtual[k] = topicData[k];
      }
    });
    if (topicData.value !== undefined && topicData.value !== null && topicData.value !== '') {
      virtual.value = topicData.value;
    } else if (jsonValue !== undefined && jsonValue !== null) {
      virtual.value = jsonValue;
    }
    if (virtual.id) {
      virtual.json_virtual = false;
    }
  }

  function buildJsonChildren(obj, depth, pathPrefix, parentMqttPath) {
    depth = depth || 0;
    pathPrefix = pathPrefix || '';
    parentMqttPath = parentMqttPath || '';
    if (depth >= MAX_DEPTH) return {};
    var children = {};

    if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
      var keys = Object.keys(obj).slice(0, MAX_KEYS);
      keys.forEach(function (key) {
        var val = obj[key];
        var jp = pathPrefix ? pathPrefix + '.' + key : key;
        var node = {
          json_virtual: true,
          json_path: jp,
          path: syntheticTopicPath(parentMqttPath, jp),
          children: {}
        };
        if (val !== null && typeof val === 'object') {
          var nested = buildJsonChildren(val, depth + 1, jp, parentMqttPath);
          node.children = nested;
          if (!nested || !Object.keys(nested).length) {
            node.value = valueToDisplay(val);
          }
        } else {
          node.value = valueToDisplay(val);
        }
        children[key] = node;
      });
      return children;
    }

    if (Array.isArray(obj)) {
      obj.slice(0, MAX_KEYS).forEach(function (val, idx) {
        var key = String(idx);
        var jp = pathPrefix ? pathPrefix + '.' + key : key;
        var node = {
          json_virtual: true,
          json_path: jp,
          path: syntheticTopicPath(parentMqttPath, jp),
          children: {}
        };
        if (val !== null && typeof val === 'object') {
          var nested = buildJsonChildren(val, depth + 1, jp, parentMqttPath);
          node.children = nested;
          if (!nested || !Object.keys(nested).length) {
            node.value = valueToDisplay(val);
          }
        } else {
          node.value = valueToDisplay(val);
        }
        children[key] = node;
      });
    }
    return children;
  }

  function mergeJsonWithExisting(jsonChildren, existing) {
    if (!jsonChildren || !existing) return;
    Object.keys(existing).forEach(function (key) {
      var existChild = existing[key];
      if (!existChild || existChild.json_virtual) return;
      if (!jsonChildren[key]) {
        jsonChildren[key] = existChild;
        return;
      }
      var virt = jsonChildren[key];
      if (!virt || typeof virt !== 'object') {
        jsonChildren[key] = existChild;
        return;
      }
      if (existChild.id) {
        overlayTopicFields(virt, existChild);
      }
      var existKids = existChild.children || {};
      if (!virt.children) virt.children = {};
      var virtKids = virt.children;
      Object.keys(existKids).forEach(function (ek) {
        if (!virtKids[ek]) virtKids[ek] = existKids[ek];
      });
      mergeJsonWithExisting(virtKids, existKids);
    });
  }

  function collectTopicsByPath(nodeMap, out) {
    out = out || {};
    if (!nodeMap) return out;
    Object.keys(nodeMap).forEach(function (key) {
      var node = nodeMap[key];
      if (!node || typeof node !== 'object') return;
      var path = String(node.path || '').trim();
      if (node.id && path) {
        out[path] = node;
      }
      if (node.children) collectTopicsByPath(node.children, out);
    });
    return out;
  }

  function overlayVirtualsByPath(nodeMap, topicsByPath) {
    if (!nodeMap || !topicsByPath) return;
    Object.keys(nodeMap).forEach(function (key) {
      var node = nodeMap[key];
      if (!node || typeof node !== 'object') return;
      var path = String(node.path || '').trim();
      if (node.json_virtual && path && topicsByPath[path] && topicsByPath[path].id) {
        overlayTopicFields(node, topicsByPath[path]);
      }
      if (node.children) overlayVirtualsByPath(node.children, topicsByPath);
    });
  }

  function attachJsonTreeToLeaf(leaf, topicsByPath) {
    if (!leaf || leaf.ignore || leaf.json_virtual || !leaf.expand_json) return;
    var parsed = tryParseJson(leaf.value);
    if (!parsed) return;
    var existing = leaf.children || {};
    var parentMqttPath = String(leaf.path || '');
    var jsonChildren = buildJsonChildren(parsed, 0, '', parentMqttPath);
    mergeJsonWithExisting(jsonChildren, existing);
    var index = topicsByPath || collectTopicsByPath(existing, {});
    // Индекс из всего дерева родителя + уже известных children
    if (!topicsByPath && leaf._topicsByPath) {
      index = leaf._topicsByPath;
    }
    overlayVirtualsByPath(jsonChildren, index);
    leaf.children = jsonChildren;
    leaf.json_expanded = true;
  }

  function walkAttachJsonTrees(nodeMap, topicsByPath) {
    if (!nodeMap || typeof nodeMap !== 'object') return;
    var index = topicsByPath || collectTopicsByPath(nodeMap, {});
    Object.keys(nodeMap).forEach(function (key) {
      var node = nodeMap[key];
      if (!node || typeof node !== 'object') return;
      if (node.children) walkAttachJsonTrees(node.children, index);
      if (node.value && !node.json_virtual && node.expand_json) {
        attachJsonTreeToLeaf(node, index);
      }
    });
  }

  global.mqttJsonTree = {
    tryParseJson: tryParseJson,
    syntheticTopicPath: syntheticTopicPath,
    buildJsonChildren: buildJsonChildren,
    attachJsonTreeToLeaf: attachJsonTreeToLeaf,
    walkAttachJsonTrees: walkAttachJsonTrees,
    collectTopicsByPath: collectTopicsByPath,
  };
})(window);
