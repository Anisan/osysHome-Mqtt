from flask_wtf import FlaskForm
from wtforms import StringField, BooleanField, RadioField, IntegerField
from wtforms.validators import DataRequired, Optional, NumberRange
from app.database import parse_int_id
from plugins.Mqtt.models.Mqtt import Topic
from plugins.Mqtt.services.topic_cache import parse_replace_name, parse_replace_value
from plugins.Mqtt.services.topic_service import save_topic

class TopicForm(FlaskForm):
    title = StringField('Title', validators=[DataRequired()])
    path = StringField('Path', validators=[DataRequired()])
    path_write = StringField('Path write', validators=[Optional()])
    linked_object = StringField('Linked object', validators=[Optional()])
    linked_property = StringField('Linked property', validators=[Optional()])
    linked_method = StringField('Linked method')
    qos = RadioField('QOS', choices=[(0, '0'), (1, '1'), (2, '2')],default=0)
    retain = BooleanField('Retain', default=False)
    replace_list = StringField('Replace list')
    readonly = BooleanField('Read only', default=False)
    only_new_value = BooleanField('Only new value',default=False)
    ignore = BooleanField('Ignore', default=False)
    expand_json = BooleanField('Expand JSON', default=False)
    update_period = IntegerField(
        'Update period',
        validators=[Optional(), NumberRange(min=0)],
        default=0,
    )

def routeTopic(request):
    id = parse_int_id(request.args.get('topic', None))

    if id:
        item = Topic.query.get_or_404(id)  # Получаем объект из базы данных или возвращаем 404, если не найден
        form = TopicForm(obj=item)  # Передаем объект в форму для редактирования
    else:
        form = TopicForm()
        item = None
        if request.method == 'GET':
            path_q = (request.args.get('path') or '').strip()
            title_q = (request.args.get('title') or '').strip()
            if path_q:
                form.path.data = path_q
                if not title_q:
                    title_q = path_q.rsplit('/', 1)[-1] or path_q
                form.title.data = title_q
            elif title_q:
                form.title.data = title_q

    if request.method == 'POST':
        form = TopicForm(request.form)
        if form.validate_on_submit():
            payload = {
                "title": form.title.data,
                "path": form.path.data,
                "path_write": form.path_write.data,
                "linked_object": form.linked_object.data,
                "linked_property": form.linked_property.data,
                "linked_method": form.linked_method.data,
                "qos": int(form.qos.data or 0),
                "retain": bool(form.retain.data),
                "replace_list": form.replace_list.data,
                "readonly": bool(form.readonly.data),
                "only_new_value": bool(form.only_new_value.data),
                "ignore": bool(form.ignore.data),
                "expand_json": bool(form.expand_json.data),
                "update_period": int(form.update_period.data or 0),
            }
            entity_id = int(id) if id else None
            save_topic(payload, entity_id=entity_id)
            return ["topics.html"]

    topic_value = item.value if item is not None else None
    topic_value_raw = topic_value
    topic_value_mapped = None
    if item is not None and topic_value is not None and item.replace_list:
        key = str(topic_value)
        name_map = parse_replace_name(item.replace_list)
        value_map = parse_replace_value(item.replace_list)
        if key in name_map:
            topic_value_mapped = name_map[key]
        elif key in value_map:
            # legacy: в value лежало уже заменённое
            topic_value_raw = value_map[key]
            topic_value_mapped = key

    return ['topic.html', {
            'id': id,
            'form': form,
            'topic_value': topic_value,
            'topic_value_raw': topic_value_raw,
            'topic_value_mapped': topic_value_mapped,
            'topic_path': item.path if item is not None else None,
            }]
