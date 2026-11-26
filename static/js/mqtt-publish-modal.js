/**
 * Модалка публикации MQTT: #mqttPublishModal + code editor (mqtt_publish_payload).
 */
(function (global) {
  var FIELD = 'mqtt_publish_payload';
  var EDITOR_ID = 'editor-' + FIELD;
  var modalEl = null;
  var modalInstance = null;
  var publishing = false;

  function $(id) {
    return document.getElementById(id);
  }

  function getModal() {
    if (!modalEl) {
      modalEl = $('mqttPublishModal');
    }
    return modalEl;
  }

  function getInstance() {
    var el = getModal();
    if (!el || typeof bootstrap === 'undefined') {
      return null;
    }
    if (!modalInstance) {
      modalInstance = bootstrap.Modal.getOrCreateInstance(el);
    }
    return modalInstance;
  }

  function getPayload() {
    if (global.__monacoEditors && global.__monacoEditors[FIELD]) {
      return global.__monacoEditors[FIELD].getValue();
    }
    if (typeof ace !== 'undefined' && $(EDITOR_ID)) {
      return ace.edit(EDITOR_ID).getValue();
    }
    var hidden = $(FIELD);
    return hidden ? (hidden.value || '') : '';
  }

  function setPayload(value) {
    var text = value == null ? '' : String(value);
    try {
      var parsed = JSON.parse(text);
      text = JSON.stringify(parsed, null, 2);
    } catch (e) {
      // raw
    }
    var hidden = $(FIELD);
    if (hidden) {
      hidden.value = text;
    }
    if (global.__monacoEditors && global.__monacoEditors[FIELD]) {
      var monacoEditor = global.__monacoEditors[FIELD];
      monacoEditor.setValue(text);
      return;
    }
    if (typeof ace !== 'undefined' && $(EDITOR_ID)) {
      ace.edit(EDITOR_ID).setValue(text, -1);
    }
  }

  function resizeEditor() {
    if (global.__monacoEditors && global.__monacoEditors[FIELD]) {
      global.__monacoEditors[FIELD].layout();
      return;
    }
    if (typeof ace !== 'undefined' && $(EDITOR_ID)) {
      ace.edit(EDITOR_ID).resize();
    }
  }

  function setStatus(message, isError) {
    var el = $('mqtt_publish_status');
    if (!el) return;
    el.textContent = message || '';
    el.classList.toggle('text-danger', !!isError);
    el.classList.toggle('text-success', !!message && !isError);
  }

  function openMqttPublishModal(options) {
    options = options || {};
    var topicInput = $('mqtt_publish_topic');
    var qosSelect = $('mqtt_publish_qos');
    var retainCheck = $('mqtt_publish_retain');
    var topicIdInput = $('mqtt_publish_topic_id');

    if (topicInput) {
      topicInput.value = options.path || '';
    }
    if (topicIdInput) {
      topicIdInput.value = options.topicId != null && options.topicId !== ''
        ? String(options.topicId)
        : '';
    }
    if (qosSelect && options.qos != null) {
      qosSelect.value = String(options.qos);
    } else if (qosSelect) {
      qosSelect.value = '0';
    }
    if (retainCheck) {
      retainCheck.checked = !!options.retain;
    }
    setPayload(options.value != null ? options.value : '');
    setStatus('');

    var instance = getInstance();
    if (!instance) {
      console.warn('mqttPublishModal is not available');
      return;
    }
    instance.show();
  }

  async function publishFromModal() {
    if (publishing) return;
    var topicInput = $('mqtt_publish_topic');
    var qosSelect = $('mqtt_publish_qos');
    var retainCheck = $('mqtt_publish_retain');
    var topicIdInput = $('mqtt_publish_topic_id');
    var btn = $('mqtt_publish_submit');

    var path = topicInput ? String(topicInput.value || '').trim() : '';
    var topicId = topicIdInput && topicIdInput.value ? topicIdInput.value : null;
    var value = getPayload();
    var qos = qosSelect ? parseInt(qosSelect.value, 10) || 0 : 0;
    var retain = retainCheck ? !!retainCheck.checked : false;

    if (!path && !topicId) {
      setStatus((getModal() && getModal().getAttribute('data-topic-required')) || 'Topic is required', true);
      return;
    }

    var body = {
      value: value,
      qos: qos,
      retain: retain,
    };
    if (path) {
      body.path = path;
    }
    if (topicId) {
      body.topic_id = topicId;
    }

    publishing = true;
    if (btn) {
      btn.disabled = true;
    }
    setStatus('');

    try {
      var response = await axios.post('/api/mqtt/publish', body);
      var data = response && response.data ? response.data : {};
      if (data.ok || data.published) {
        var okText = (getModal() && getModal().getAttribute('data-published-text')) || 'Message published';
        setStatus(okText, false);
        if (typeof showAlert === 'function') {
          showAlert(okText);
        }
        var instance = getInstance();
        if (instance) {
          instance.hide();
        }
      } else {
        var failText = (getModal() && getModal().getAttribute('data-failed-text')) || 'Publish failed';
        setStatus(failText, true);
      }
    } catch (err) {
      var msg = failMessage(err);
      setStatus(msg, true);
    } finally {
      publishing = false;
      if (btn) {
        btn.disabled = false;
      }
    }
  }

  function failMessage(err) {
    var fallback = (getModal() && getModal().getAttribute('data-failed-text')) || 'Publish failed';
    if (!err) return fallback;
    if (err.response && err.response.data) {
      var data = err.response.data;
      if (typeof data === 'string' && data) return data;
      if (data.message) return data.message;
      if (data.msg) return data.msg;
    }
    if (err.message) return err.message;
    return fallback;
  }

  function bindUi() {
    var el = getModal();
    if (!el || el._mqttPublishBound) return;
    el._mqttPublishBound = true;

    el.addEventListener('shown.bs.modal', function () {
      resizeEditor();
      var topicInput = $('mqtt_publish_topic');
      if (topicInput && !topicInput.value) {
        topicInput.focus();
      }
    });

    var btn = $('mqtt_publish_submit');
    if (btn) {
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        publishFromModal();
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindUi);
  } else {
    bindUi();
  }

  global.openMqttPublishModal = openMqttPublishModal;
})(window);
