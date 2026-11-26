/**
 * Показ MQTT value в ядровой showContentModal (pretty JSON / truncated) + Prism.
 * Тема подсветки — как в plugins/Objects (code-block + data-bs-theme).
 */
(function (global) {
  var PREVIEW_LIMIT = 100000;
  var TRUNCATE_SHOW = 50000;
  var PRISM_BASE = '/static/assets/plugins/prism';
  var prismLoading = null;

  function escapeHtml(text) {
    return String(text)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function formatMqttValue(raw) {
    var text = raw == null ? '' : String(raw);
    var truncated = false;
    if (text.length > PREVIEW_LIMIT) {
      text = text.slice(0, TRUNCATE_SHOW);
      truncated = true;
    }
    var pretty = text;
    var isJson = false;
    try {
      var parsed = JSON.parse(text);
      pretty = JSON.stringify(parsed, null, 2);
      isJson = true;
    } catch (e) {
      // raw
    }
    if (truncated) {
      pretty += '\n\n(truncated, original length ' + String(raw).length + ')';
    }
    return { text: pretty, isJson: isJson };
  }

  function loadScript(src) {
    return new Promise(function (resolve, reject) {
      var existing = document.querySelector('script[src="' + src + '"]');
      if (existing) {
        if (existing.getAttribute('data-loaded') === '1') {
          resolve();
          return;
        }
        existing.addEventListener('load', function () { resolve(); });
        existing.addEventListener('error', function () { reject(new Error('Failed to load ' + src)); });
        return;
      }
      var script = document.createElement('script');
      script.src = src;
      script.async = true;
      script.onload = function () {
        script.setAttribute('data-loaded', '1');
        resolve();
      };
      script.onerror = function () { reject(new Error('Failed to load ' + src)); };
      document.head.appendChild(script);
    });
  }

  function loadCss(href) {
    if (document.querySelector('link[href="' + href + '"]')) {
      return;
    }
    var link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = href;
    document.head.appendChild(link);
  }

  /**
   * Стили как в plugins/Objects/templates/includes/code_block_styles.html
   * (+ токены JSON: property / boolean / null).
   */
  function ensureCodeBlockStyles() {
    if (document.getElementById('mqtt-code-block-style')) {
      return;
    }
    var style = document.createElement('style');
    style.id = 'mqtt-code-block-style';
    style.textContent = [
      '.code-block {',
      "  font-family: 'Consolas', 'Monaco', 'Courier New', monospace;",
      '  font-size: 0.9rem;',
      '  line-height: 1.6;',
      '  max-height: 600px;',
      '  overflow-y: auto;',
      '  margin: 0;',
      '  white-space: pre-wrap;',
      '  word-break: break-word;',
      '  background-color: #f8f9fa !important;',
      '  border-color: #dee2e6 !important;',
      '  color: #212529 !important;',
      '}',
      '.code-block code {',
      '  display: block;',
      '  width: 100%;',
      '  background: transparent !important;',
      '  font-family: inherit;',
      '  font-size: inherit;',
      '  line-height: inherit;',
      '  color: #212529 !important;',
      '  padding: 0;',
      '}',
      '.code-block .token.keyword,',
      '.code-block .token.boolean,',
      '.code-block .token.null,',
      '.code-block .token.property { color: #0066cc !important; }',
      '.code-block .token.string { color: #008000 !important; }',
      '.code-block .token.number { color: #098658 !important; }',
      '.code-block .token.comment { color: #6a737d !important; font-style: italic; }',
      '.code-block .token.function { color: #795e26 !important; }',
      '.code-block .token.operator,',
      '.code-block .token.punctuation { color: #212529 !important; background: none !important; }',
      'code[class*="language-"] { text-shadow: none !important; }',
      '.language-css .token.string,',
      '.style .token.string,',
      '.token.entity,',
      '.token.operator,',
      '.token.url { background: none !important; }',
      'html[data-bs-theme="dark"] .code-block,',
      '[data-bs-theme="dark"] .code-block,',
      'body[data-bs-theme="dark"] .code-block {',
      '  background-color: #1e1e1e !important;',
      '  border-color: rgba(255, 255, 255, 0.1) !important;',
      '  color: #d4d4d4 !important;',
      '}',
      'html[data-bs-theme="dark"] .code-block code,',
      '[data-bs-theme="dark"] .code-block code,',
      'body[data-bs-theme="dark"] .code-block code { color: #d4d4d4 !important; }',
      'html[data-bs-theme="dark"] .code-block .token.keyword,',
      '[data-bs-theme="dark"] .code-block .token.keyword,',
      'body[data-bs-theme="dark"] .code-block .token.keyword,',
      'html[data-bs-theme="dark"] .code-block .token.boolean,',
      '[data-bs-theme="dark"] .code-block .token.boolean,',
      'body[data-bs-theme="dark"] .code-block .token.boolean,',
      'html[data-bs-theme="dark"] .code-block .token.null,',
      '[data-bs-theme="dark"] .code-block .token.null,',
      'body[data-bs-theme="dark"] .code-block .token.null,',
      'html[data-bs-theme="dark"] .code-block .token.property,',
      '[data-bs-theme="dark"] .code-block .token.property,',
      'body[data-bs-theme="dark"] .code-block .token.property { color: #569cd6 !important; }',
      'html[data-bs-theme="dark"] .code-block .token.string,',
      '[data-bs-theme="dark"] .code-block .token.string,',
      'body[data-bs-theme="dark"] .code-block .token.string { color: #ce9178 !important; }',
      'html[data-bs-theme="dark"] .code-block .token.number,',
      '[data-bs-theme="dark"] .code-block .token.number,',
      'body[data-bs-theme="dark"] .code-block .token.number { color: #b5cea8 !important; }',
      'html[data-bs-theme="dark"] .code-block .token.comment,',
      '[data-bs-theme="dark"] .code-block .token.comment,',
      'body[data-bs-theme="dark"] .code-block .token.comment { color: #6a9955 !important; font-style: italic; }',
      'html[data-bs-theme="dark"] .code-block .token.function,',
      '[data-bs-theme="dark"] .code-block .token.function,',
      'body[data-bs-theme="dark"] .code-block .token.function { color: #dcdcaa !important; }',
      'html[data-bs-theme="dark"] .code-block .token.operator,',
      '[data-bs-theme="dark"] .code-block .token.operator,',
      'body[data-bs-theme="dark"] .code-block .token.operator,',
      'html[data-bs-theme="dark"] .code-block .token.punctuation,',
      '[data-bs-theme="dark"] .code-block .token.punctuation,',
      'body[data-bs-theme="dark"] .code-block .token.punctuation { color: #d4d4d4 !important; }',
    ].join('\n');
    document.head.appendChild(style);
  }

  function ensurePrism() {
    ensureCodeBlockStyles();
    if (global.Prism && global.Prism.languages && global.Prism.languages.json) {
      return Promise.resolve(global.Prism);
    }
    if (prismLoading) {
      return prismLoading;
    }
    loadCss(PRISM_BASE + '/prism.min.css');
    prismLoading = loadScript(PRISM_BASE + '/prism.min.js')
      .then(function () {
        return loadScript(PRISM_BASE + '/prism-json.min.js');
      })
      .then(function () {
        return global.Prism;
      })
      .catch(function (err) {
        console.warn('Prism load failed:', err);
        prismLoading = null;
        return null;
      });
    return prismLoading;
  }

  function highlightElement(preEl) {
    if (!preEl || !global.Prism || typeof global.Prism.highlightElement !== 'function') {
      return;
    }
    var codeEl = preEl.querySelector('code') || preEl;
    global.Prism.highlightElement(codeEl);
  }

  function openMqttValueModal(title, value) {
    if (typeof showContentModal !== 'function') {
      console.warn('showContentModal is not available');
      return;
    }
    var formatted = formatMqttValue(value);
    var langClass = formatted.isJson ? 'language-json' : 'language-none';
    var html =
      '<pre class="code-block border rounded p-3 mb-0" style="overflow-x: auto;">' +
      '<code class="' + langClass + '">' +
      escapeHtml(formatted.text) +
      '</code></pre>';

    showContentModal({
      title: title || 'MQTT',
      html: html,
      size: 'lg',
      scrollable: true,
      centered: true,
    });

    ensurePrism().then(function (Prism) {
      if (!Prism) return;
      var body = document.getElementById('appContentModalBody');
      if (!body) return;
      var pre = body.querySelector('pre.code-block');
      if (pre) {
        highlightElement(pre);
      }
    });
  }

  function isBulkyValue(value) {
    if (value == null) return false;
    var text = String(value).trim();
    if (!text) return false;
    if (text.length > 64) return true;
    return text.charAt(0) === '{' || text.charAt(0) === '[';
  }

  function previewValue(value, maxLen) {
    maxLen = maxLen || 64;
    var text = value == null ? '' : String(value);
    if (text.length <= maxLen) return text;
    return text.slice(0, maxLen) + '…';
  }

  /** replace_list → { mqtt→prop, prop→mqtt } */
  function parseReplaceMaps(replaceList) {
    var nameMap = {};
    var valueMap = {};
    if (!replaceList) return { nameMap: nameMap, valueMap: valueMap };
    String(replaceList).split(',').forEach(function (pair) {
      pair = String(pair || '').trim();
      if (!pair || pair.indexOf('=') < 0) return;
      var parts = pair.split('=');
      var key = String(parts[0] || '').trim();
      var val = String(parts.slice(1).join('=') || '').trim();
      if (key) nameMap[key] = val;
      if (val) valueMap[val] = key;
    });
    return { nameMap: nameMap, valueMap: valueMap };
  }

  /**
   * Подпись value с учётом replace_list: «mqtt → prop».
   * Поддерживает и сырой payload, и legacy (уже заменённый) value.
   */
  function formatValueWithReplace(raw, replaceList, maxLen) {
    maxLen = maxLen || 64;
    if (raw == null || raw === '' || !replaceList) {
      return previewValue(raw, maxLen);
    }
    var maps = parseReplaceMaps(replaceList);
    var s = String(raw);
    var mqttVal = s;
    var linkedVal = null;
    if (Object.prototype.hasOwnProperty.call(maps.nameMap, s)) {
      linkedVal = maps.nameMap[s];
    } else if (Object.prototype.hasOwnProperty.call(maps.valueMap, s)) {
      mqttVal = maps.valueMap[s];
      linkedVal = s;
    }
    if (linkedVal == null || linkedVal === mqttVal) {
      return previewValue(raw, maxLen);
    }
    var half = Math.max(16, Math.floor((maxLen - 3) / 2));
    return previewValue(mqttVal, half) + ' → ' + previewValue(linkedVal, half);
  }

  global.openMqttValueModal = openMqttValueModal;
  global.mqttValueHelpers = {
    isBulkyValue: isBulkyValue,
    previewValue: previewValue,
    parseReplaceMaps: parseReplaceMaps,
    formatValueWithReplace: formatValueWithReplace,
    formatMqttValue: function (raw) {
      return formatMqttValue(raw).text;
    },
  };
})(window);
