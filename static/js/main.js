new Vue({
    el: '#mqtt_app',
    delimiters: ['[[', ']]'], // Измененные разделители
    data: {
        topicTree: {},
        expandedState: {},
        only_linked: false,
        filterText:"",
        loading: true,
        refreshed: false,
        socket:null,
        connectionStatus: "unknown",
        reconnectAttempts: 0,
        messagesReceived: 0,
        messagesSent: 0,
        avgRate: 0,
        rxRate: 0,
        txRate: 0,
        refreshText: '',
        updatedText: '',
    },
    async created() {
      // Получаем переводы из data-атрибутов
      const appElement = document.getElementById('mqtt_app');
      this.refreshText = appElement.getAttribute('data-refresh-text') || 'Обновить';
      this.updatedText = appElement.getAttribute('data-updated-text') || 'Обновлено';
      const urlQ = appElement.getAttribute('data-q') || '';

      await this.fetchTopics(urlQ)
      this.restoreExpandedState(); // Восстановление состояния из localStorage
      this.only_linked = JSON.parse(localStorage.getItem('only_linked_mqtt')) || false;
      this.filterText = urlQ || localStorage.getItem('filter_text_mqtt') || '';
      this.connectSocket();
      this.fetchConnectionStatus();
      // Обновляем статус каждые 5 секунд
      setInterval(() => {
        this.fetchConnectionStatus();
      }, 5000);
    },
    mounted() {
      this.$on('mqtt-topic-deleted', (topicId) => {
        this.removeTopicById(this.topicTree, topicId);
        // Подтянуть дерево с сервера (на случай расхождений с JSON-разбором)
        this.fetchTopics();
      });
    },
    watch: {
      only_linked(value){
        localStorage.setItem('only_linked_mqtt', JSON.stringify(value))
      },
      filterText(value){
        localStorage.setItem('filter_text_mqtt', value)
      }
    },
    computed: {
      filteredData(){
        if (this.only_linked || this.filterText != "") {
          return this.filterTree(this.topicTree)
        }
        return this.topicTree
      },
      connectionStatusClass() {
        const status = this.connectionStatus.toLowerCase();
        if (status === 'connected') return 'bg-success';
        if (status === 'connecting') return 'bg-warning';
        if (status === 'error') return 'bg-danger';
        return 'bg-secondary';
      },
      connectionStatusIcon() {
        const status = this.connectionStatus.toLowerCase();
        if (status === 'connected') return 'fa-circle-check';
        if (status === 'connecting') return 'fa-circle-notch fa-spin';
        if (status === 'error') return 'fa-circle-exclamation';
        return 'fa-circle-question';
      },
      connectionStatusText() {
        const status = this.connectionStatus.toLowerCase();
        const texts = {
          'connected': 'Подключено к MQTT брокеру',
          'connecting': 'Подключение к MQTT брокеру...',
          'disconnected': 'Отключено от MQTT брокера',
          'error': 'Ошибка подключения к MQTT брокеру',
          'unknown': 'Статус подключения неизвестен'
        };
        return texts[status] || texts['unknown'];
      },
      refreshButtonText() {
        return this.refreshed ? this.updatedText : this.refreshText;
      },
      refreshButtonTitle() {
        return this.refreshed ? this.updatedText : this.refreshText;
      },
      trafficStatsTitle() {
        return 'RX ' + this.rxRate + ' / TX ' + this.txRate + ' msg/s';
      }
    },
    methods: {
      applyTrafficStats(data) {
        if (!data) return;
        this.messagesReceived = data.messages_received || 0;
        this.messagesSent = data.messages_sent || 0;
        this.avgRate = data.avg_rate != null ? data.avg_rate : 0;
        this.rxRate = data.rx_rate != null ? data.rx_rate : 0;
        this.txRate = data.tx_rate != null ? data.tx_rate : 0;
      },
      connectSocket() {
        this.socket = io(); // Подключаемся к серверу
        this.socket.emit('subscribeData',["Mqtt"]);
        this.socket.on('Mqtt', (data) => {
          if (data.operation == "updateTopic"){
            const updatedData = data.data
            //console.log('Received updated topics:', updatedData);
            // Обновляем данные в дереве
              const topic = updatedData['path']
              const parts = topic.split('/');
              let currentLevel = this.topicTree;
              for (let i = 0; i < parts.length - 1; i++) {
                var part = parts[i]
                if (part == "") part = "/"
                if (!currentLevel[part] || !currentLevel[part].children) {
                  currentLevel[part] = { children: {} };
                }
                currentLevel = currentLevel[part].children;
              }
              const leafKey = parts[parts.length - 1];
              if (!currentLevel[leafKey]) {
                currentLevel[leafKey] = { children: {} };
              }
              const leaf = currentLevel[leafKey];
              leaf['value'] = updatedData['value'];
              leaf['updated'] = updatedData['updated'];
              if (updatedData['ignore'] !== undefined) {
                leaf['ignore'] = updatedData['ignore'];
              }
              if (updatedData['expand_json'] !== undefined) {
                leaf['expand_json'] = updatedData['expand_json'];
              }
              if (updatedData['id'] !== undefined) {
                leaf['id'] = updatedData['id'];
                leaf['json_virtual'] = false;
              }
              ['linked_object', 'linked_property', 'linked_method', 'title',
               'only_new_value', 'readonly', 'path_write', 'replace_list'].forEach(function (k) {
                if (updatedData[k] !== undefined) {
                  leaf[k] = updatedData[k];
                }
              });
              if (window.mqttJsonTree && leaf.expand_json) {
                var topicsIndex = window.mqttJsonTree.collectTopicsByPath(this.topicTree, {});
                window.mqttJsonTree.attachJsonTreeToLeaf(leaf, topicsIndex);
              } else if (!leaf.expand_json && leaf.json_expanded) {
                // Снять виртуальные JSON-дети, оставить path-children
                var kept = {};
                Object.keys(leaf.children || {}).forEach(function (k) {
                  if (leaf.children[k] && !leaf.children[k].json_virtual) {
                    kept[k] = leaf.children[k];
                  }
                });
                leaf.children = kept;
                leaf.json_expanded = false;
              }
          } else if (data.operation == "connectionStatus") {
            // Обновляем статус подключения из WebSocket
            const statusData = data.data;
            this.connectionStatus = statusData.status || 'unknown';
            this.reconnectAttempts = statusData.reconnect_attempts || 0;
            this.applyTrafficStats(statusData);
          }
        });
      },
      async fetchConnectionStatus() {
        try {
          const response = await axios.get('/api/mqtt/status');
          if (response.data) {
            this.connectionStatus = response.data.status || 'unknown';
            this.reconnectAttempts = response.data.reconnect_attempts || 0;
            this.applyTrafficStats(response.data);
          }
        } catch (error) {
          console.error("Error fetching connection status:", error);
          this.connectionStatus = 'error';
        }
      },
        async fetchTopics(serverQ) {
            this.loading = true
            this.refreshed = false
            try {
              const params = {};
              // Клик по кнопке передаёт MouseEvent — игнорируем не-строки
              const rawQ = (typeof serverQ === 'string') ? serverQ : (this.filterText || '');
              const q = String(rawQ).trim();
              // Серверный фильтр при явном q (URL) или при Refresh с длинным фильтром
              if (q.length >= 2) {
                params.q = q;
              }
              params._ts = Date.now();
              const response = await axios.get('/api/mqtt/topics', { params });
              const tree = response.data || {};
              if (window.mqttJsonTree) {
                window.mqttJsonTree.walkAttachJsonTrees(tree);
              }
              this.topicTree = tree;
            } catch (error) {
              console.error("Error fetching topics:", error);
            }
            this.loading = false
            this.refreshed = true
            setTimeout(() => {
              this.refreshed = false
            }, 2000)
          },
          restoreExpandedState() {
            const savedState = localStorage.getItem('expandedStateMqtt');
            if (savedState) {
              this.expandedState = JSON.parse(savedState);
            }
          },
          saveExpandedState() {
            localStorage.setItem('expandedStateMqtt', JSON.stringify(this.expandedState));
          },
          clearFilter() {
            this.filterText = '';
            this.fetchTopics('');
          },
          keepRealChildren(children) {
            const real = {};
            if (!children) return real;
            for (const key of Object.keys(children)) {
              const child = children[key];
              if (!child || child.json_virtual) continue;
              const nested = this.keepRealChildren(child.children);
              if (child.id || Object.keys(nested).length > 0) {
                real[key] = Object.assign({}, child, { children: nested });
              }
            }
            return real;
          },
          removeTopicById(tree, topicId) {
            if (!tree || topicId == null) return false;
            const id = Number(topicId);
            for (const key of Object.keys(tree)) {
              const node = tree[key];
              if (!node) continue;
              if (Number(node.id) === id) {
                // Убираем виртуальные JSON-потомки; реальные path-дети оставляем
                const realChildren = this.keepRealChildren(node.children);
                if (Object.keys(realChildren).length > 0) {
                  this.$set(tree, key, { children: realChildren });
                } else {
                  this.$delete(tree, key);
                }
                return true;
              }
              if (node.children && this.removeTopicById(node.children, id)) {
                const realChildren = this.keepRealChildren(node.children);
                if (Object.keys(realChildren).length === 0 && !node.id) {
                  this.$delete(tree, key);
                } else if (Object.keys(realChildren).length !== Object.keys(node.children || {}).length) {
                  this.$set(node, 'children', realChildren);
                }
                return true;
              }
            }
            return false;
          },
          filterTree(tree) {
            const filter = this.filterText.toLowerCase();
            const filteredTree = {};
            for (const key in tree) {
              const value = tree[key];
              // Проверяем соответствие фильтру
              let match = false;
              if (filter == '') match = true;
              if (key.toLowerCase().includes(filter)) match = true;
              if (value.linked_object && value.linked_object.toLowerCase().includes(filter)) match = true;
              if (value.linked_property && value.linked_property.toLowerCase().includes(filter)) match = true;
              if (value.linked_method && value.linked_method.toLowerCase().includes(filter)) match = true;
              if (this.only_linked)
              {
                 const link = value.linked_object !== undefined && value.linked_object != null && value.linked_object != ""
                 match = match && link
              }

              if (match) {
                filteredTree[key] = { ...value }; // Добавляем текущий узел
              } else if (value.children) {
                const children = this.filterTree(value.children);
                if (Object.keys(children).length > 0) {
                  filteredTree[key] = { ...value, children }; // Добавляем узел с детьми
                }
              }
            }
            return filteredTree;
          },
    }
  });