Vue.component('tree-view', {
    delimiters: ['{{', '}}'],
    props: ['data', 'expandedState'],
    data() {
        return {
            search: '',
            isOpen: false,
            selectedKey: null,
            initialSet: true
        };
    },
    watch: {
        value(newVal) {
            this.selectedKey = newVal;
        },
        selectedKey(newVal) {
            if (!this.initialSet) {
                this.$emit('changed', newVal);
            }
            this.$emit('input', newVal);
            this.initialSet = false;
        }
    },
    methods: {
        hasChildren(value) {
            return value.children && Object.keys(value.children).length > 0;
        },
        isExpanded(key) {
            return this.expandedState[key] === true;
        },
        toggle(key) {
            if (this.hasChildren(this.data[key])) {
                this.$set(this.expandedState, key, !this.isExpanded(key));
                this.$emit('save-expanded-state');
            }
        },
        childCount(value) {
            if (!value || !value.children) return 0;
            return Object.keys(value.children).length;
        },
        isBulky(value) {
            if (window.mqttValueHelpers) {
                return window.mqttValueHelpers.isBulkyValue(value);
            }
            const text = value == null ? '' : String(value).trim();
            return text.length > 64 || text.charAt(0) === '{' || text.charAt(0) === '[';
        },
        preview(value) {
            if (window.mqttValueHelpers) {
                return window.mqttValueHelpers.previewValue(value, 64);
            }
            const text = value == null ? '' : String(value);
            return text.length > 64 ? text.slice(0, 64) + '…' : text;
        },
        previewNode(node) {
            if (window.mqttValueHelpers && window.mqttValueHelpers.formatValueWithReplace) {
                return window.mqttValueHelpers.formatValueWithReplace(
                    node.value, node.replace_list, 64
                );
            }
            return this.preview(node.value);
        },
        openValue(event, node) {
            if (event) {
                event.stopPropagation();
                event.preventDefault();
            }
            if (!node || node.value == null) return;
            const title = node.path || node.json_path || node.title || 'MQTT';
            let show = node.value;
            if (window.mqttValueHelpers && window.mqttValueHelpers.formatValueWithReplace
                && node.replace_list) {
                show = window.mqttValueHelpers.formatValueWithReplace(
                    node.value, node.replace_list, 10000
                );
            }
            if (window.openMqttValueModal) {
                window.openMqttValueModal(title, show);
            }
        },
        showScalarValue(node) {
            if (node.value == null || node.value === '') return false;
            // У развёрнутого JSON-родителя не дублируем огромный raw — есть children
            if (node.json_expanded && this.hasChildren(node)) return false;
            return true;
        },
        addTopicHref(key, node) {
            const path = (node && node.path) ? String(node.path) : '';
            const title = key != null ? String(key) : '';
            let href = '?op=add';
            if (path) href += '&path=' + encodeURIComponent(path);
            if (title) href += '&title=' + encodeURIComponent(title);
            return href;
        },
        publishPath(node) {
            if (!node) return '';
            const write = node.path_write != null ? String(node.path_write).trim() : '';
            if (write) return write;
            return node.path != null ? String(node.path).trim() : '';
        },
        canPublish(node) {
            return !!this.publishPath(node);
        },
        openPublish(event, node) {
            if (event) {
                event.stopPropagation();
                event.preventDefault();
            }
            const path = this.publishPath(node);
            if (!path || !window.openMqttPublishModal) return;
            window.openMqttPublishModal({
                path: path,
                topicId: node.id || null,
                value: node.value != null ? node.value : '',
                qos: node.qos != null ? node.qos : 0,
                retain: !!node.retain,
            });
        },
        publishTitle() {
            const app = document.getElementById('mqtt_app');
            return (app && app.getAttribute('data-publish-title')) || 'Publish';
        },
        confirmDeleteMessage() {
            const app = document.getElementById('mqtt_app');
            return (app && app.getAttribute('data-confirm-delete')) || 'Are you sure? Please confirm.';
        },
        async deleteTopic(event, node) {
            if (event) {
                event.stopPropagation();
                event.preventDefault();
            }
            if (!node || !node.id) return;

            const message = this.confirmDeleteMessage();
            let confirmed = false;
            if (typeof window.showConfirm === 'function') {
                confirmed = await window.showConfirm(message, { danger: true });
            } else {
                confirmed = window.confirm(message);
            }
            if (!confirmed) return;

            try {
                await axios.delete('/api/mqtt/topics/' + node.id);
                this.$root.$emit('mqtt-topic-deleted', node.id);
            } catch (error) {
                console.error('Error deleting topic:', error);
                const app = document.getElementById('mqtt_app');
                const failed = (app && app.getAttribute('data-delete-failed')) || 'Delete failed';
                if (window.toastr) {
                    window.toastr.error(failed);
                } else {
                    alert(failed);
                }
            }
        }
    },
    mounted() {
        this.selectedKey = this.value;
    },
    template: `
    <ul class="tree">
      <li v-for="(value, key) in data" :key="key">
        <div @click="toggle(key)" class="d-flex align-items-center flex-wrap">
            <i v-if="hasChildren(value) && !isExpanded(key)" class="fas fa-folder me-2" style="font-size: 1.2rem;"></i>
            <i v-if="hasChildren(value) && isExpanded(key)" class="fas fa-folder-open me-2" style="font-size: 1.2rem;"></i>
            <a v-if="value.id" :href="'?op=edit&topic='+value.id" @click.stop>{{ key }}</a>
            <a v-else-if="value.json_virtual && value.path"
               :href="addTopicHref(key, value)"
               @click.stop
               :title="'Add topic ' + value.path">{{ key }}</a>
            <strong v-else>{{ key }}</strong>

            <button v-if="canPublish(value)" type="button"
                    class="btn btn-link btn-sm p-0 ms-2 tree-publish-btn"
                    :title="publishTitle()"
                    @click="openPublish($event, value)">
              <i class="fas fa-paper-plane"></i>
            </button>

            <span v-if="value.json_expanded" class="badge bg-info ms-2 tree-json-badge"
                  @click="openValue($event, value)" title="Show JSON">
              JSON · {{ childCount(value) }}
            </span>
            
            <span v-if="showScalarValue(value)" class="ms-2 tree-value-wrap">
                <span
                  class="tree-value"
                  :class="{ 'tree-value-clickable': isBulky(value.value) && !value.json_expanded }"
                  @click="isBulky(value.value) && !value.json_expanded && openValue($event, value)"
                >: {{ previewNode(value) }}</span>
                <span
                  v-if="isBulky(value.value) && !value.json_expanded"
                  class="badge bg-info ms-1 tree-json-badge"
                  @click="openValue($event, value)"
                >JSON</span>
            </span>

            <span v-if="value.ignore" class="badge bg-warning text-dark ms-1">ignore</span>
            <a v-if="value.linked_object && value.linked_property" class="tree-link badge bg-secondary ms-1"
               :href="'/admin/Objects?view=object&object='+value.linked_object+'&tab=properties'"
               @click.stop>{{ value.linked_object }}.{{value.linked_property}}</a>
            <a v-if="value.linked_object && value.linked_method" class="tree-link badge bg-secondary ms-1"
               :href="'/admin/Objects?view=object&object='+value.linked_object+'&tab=methods'"
               @click.stop>{{ value.linked_object }}.{{value.linked_method}}</a>
            <small v-if="value.updated" class="fw-light ms-1">{{value.updated}}</small>
            <button v-if="value.id" type="button"
                    class="btn btn-link btn-sm p-0 ms-2 link"
                    title="Delete"
                    @click="deleteTopic($event, value)">
              <i class="feather icon-trash text-danger"></i>
            </button>
        </div>
        <tree-view v-if="value.children && isExpanded(key)"
                   :data="value.children"
                   :expanded-state="expandedState"
                   @save-expanded-state="$emit('save-expanded-state')"></tree-view>
      </li>
    </ul>
    `
});
