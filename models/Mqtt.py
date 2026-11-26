
from sqlalchemy import Index

from app.database import Column, SurrogatePK, db


class Topic(SurrogatePK, db.Model):
    __tablename__ = 'mqtt_topics'
    __table_args__ = (
        Index('ix_mqtt_topics_path', 'path'),
    )
    title = Column(db.String(100))
    updated = Column(db.DateTime)
    value = Column(db.Text)
    path = Column(db.String(255))
    path_write = Column(db.String(255))
    linked_object = Column(db.String(255))
    linked_property = Column(db.String(255))
    linked_method = Column(db.String(255))
    qos = Column(db.Integer, default=0)
    retain = Column(db.Boolean, default=False)
    replace_list = Column(db.String(255))
    readonly = Column(db.Boolean, default=False)
    only_new_value = Column(db.Boolean, default=False)
    ignore = Column(db.Boolean, default=False)
    update_period = Column(db.Integer, default=0)
    expand_json = Column(db.Boolean, default=False)
