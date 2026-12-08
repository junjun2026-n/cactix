# 文件名称：storage.py | 生成日期：2026-11-27 | 修改日期：2026-11-27
# 版本信息：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：数据库、密码与 SNMP 凭据存储；注意：迁移时同时保存密钥文件。
import hashlib
import hmac
import os
import secrets
import json
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import create_engine, Column, Integer, String, Float, Boolean, Text, Index, event, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class Device(Base):
    __tablename__ = 'devices'
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    kind = Column(String(20), nullable=False)
    host = Column(String(253), default='')
    port = Column(Integer, default=161)
    secret = Column(Text, default='')
    enabled = Column(Boolean, default=True)
    description = Column(Text, default='')
    status = Column(String(20), default='pending')
    last_poll = Column(Float, default=0)
    error = Column(Text, default='')
    latency_ms = Column(Float, nullable=True)
    tls = Column(Boolean, default=False)
    grpc_service = Column(String(253), default='')
    brand = Column(String(80), default='')
    model = Column(String(120), default='')


class Interface(Base):
    __tablename__ = 'interfaces'
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    if_index = Column(Integer, default=0)
    speed = Column(Float, default=0)
    enabled = Column(Boolean, default=True)
    status = Column(String(40), default='unknown')
    in_counter = Column(String(30), nullable=True)
    out_counter = Column(String(30), nullable=True)
    counter_time = Column(Float, nullable=True)
    uptime = Column(Float, nullable=True)
    __table_args__ = (Index('interface_unique', 'device_id', 'name', unique=True),)


class InterfacePolicy(Base):
    __tablename__ = 'interface_policies'
    interface_id = Column(Integer, primary_key=True)
    enabled = Column(Boolean, default=True, nullable=False)
    threshold = Column(Float, nullable=True)


class Sample(Base):
    __tablename__ = 'samples'
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, nullable=False)
    interface_id = Column(Integer, nullable=True)
    metric = Column(String(40), nullable=False)
    ts = Column(Float, nullable=False)
    value = Column(Float, nullable=True)
    __table_args__ = (Index('sample_lookup', 'device_id', 'metric', 'ts'), Index('sample_time', 'ts'),)


class Alert(Base):
    __tablename__ = 'alerts'
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, index=True)
    key = Column(String(160), nullable=False)
    title = Column(String(240), nullable=False)
    opened = Column(Float, nullable=False)
    recovered = Column(Float, nullable=True)
    acknowledged = Column(Boolean, default=False)


class Setting(Base):
    __tablename__ = 'settings'
    key = Column(String(80), primary_key=True)
    value = Column(Text, nullable=False)


class TopologyLink(Base):
    __tablename__ = 'topology_links'
    id = Column(Integer, primary_key=True)
    source = Column(Integer, nullable=False, index=True)
    target = Column(Integer, nullable=False, index=True)
    source_interface = Column(Integer, nullable=True)
    target_interface = Column(Integer, nullable=True)
    label = Column(String(120), default='')
    line_width = Column(Float, nullable=False, default=3)
    bandwidth_bps = Column(Float, nullable=True)
    curve_x = Column(Float, nullable=True)
    curve_y = Column(Float, nullable=True)


class TopologyNode(Base):
    __tablename__ = 'topology_nodes'
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    host = Column(String(255), default='')
    graphic = Column(String(30), default='site')
    notes = Column(Text, default='')


class TopologyPosition(Base):
    __tablename__ = 'topology_positions'
    device_id = Column(Integer, primary_key=True)
    x = Column(Float, nullable=False)
    y = Column(Float, nullable=False)


class ProbeConfig(Base):
    __tablename__ = 'probe_config'
    device_id = Column(Integer, primary_key=True)
    value = Column(Text, nullable=False)


class GnmiSnapshot(Base):
    __tablename__ = 'gnmi_snapshots'
    device_id = Column(Integer, primary_key=True)
    collected_at = Column(Float, nullable=False)
    value = Column(Text, nullable=False)


class LoginSession(Base):
    __tablename__ = 'login_sessions'
    token_hash = Column(String(64), primary_key=True)
    expires = Column(Float, nullable=False)


class CollectionTemplate(Base):
    __tablename__ = 'collection_templates'
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    value = Column(Text, nullable=False)


class TemplateBinding(Base):
    __tablename__ = 'template_bindings'
    device_id = Column(Integer, primary_key=True)
    template_id = Column(Integer, nullable=False)


class DeviceLog(Base):
    __tablename__ = 'device_logs'
    id = Column(Integer, primary_key=True)
    received = Column(Float, nullable=False, index=True)
    source = Column(String(253), nullable=False)
    severity = Column(Integer, nullable=False)
    facility = Column(Integer, nullable=True)
    message = Column(Text, nullable=False)


def password_hash(password):
    salt = secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    return salt + ':' + digest


def verify_password(password, stored):
    salt, digest = stored.split(':')
    actual = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1).hex()
    return hmac.compare_digest(actual, digest)


class Store:
    def __init__(self, url=None, data_dir=None):
        self.data_dir = Path(data_dir or os.getenv('CACTIX_DATA_DIR', Path(__file__).parent / 'data'))
        self.data_dir.mkdir(parents=True, exist_ok=True)
        key = os.getenv('CACTIX_SECRET_KEY')
        key_path = self.data_dir / 'secret.key'
        if not key:
            if not key_path.exists():
                try:
                    with key_path.open('xb') as stream:
                        stream.write(Fernet.generate_key())
                    key_path.chmod(0o600)
                except FileExistsError:
                    pass
            key = key_path.read_text().strip()
        self.cipher = Fernet(key)
        saved_url = None
        config_path = self.data_dir / 'database.enc'
        if not url and not os.getenv('CACTIX_DATABASE_URL') and config_path.exists():
            saved_url = json.loads(self.cipher.decrypt(config_path.read_bytes()))['url']
        self.url = url or os.getenv('CACTIX_DATABASE_URL') or saved_url or f'sqlite:///{(self.data_dir / "cactix.db").as_posix()}'
        self.engine = create_engine(self.url, pool_pre_ping=True, connect_args={'check_same_thread': False, 'timeout': 20} if self.url.startswith('sqlite') else {})
        if self.url.startswith('sqlite'):
            @event.listens_for(self.engine, 'connect')
            def configure(connection, record):
                connection.execute('PRAGMA journal_mode=WAL')
        self.session = sessionmaker(self.engine, expire_on_commit=False)
        Base.metadata.create_all(self.engine)
        columns = {column['name'] for column in inspect(self.engine).get_columns('devices')}
        link_columns = {column['name'] for column in inspect(self.engine).get_columns('topology_links')}
        with self.engine.begin() as connection:
            for field, length in (('brand', 80), ('model', 120)):
                if field not in columns:
                    connection.execute(text(f"ALTER TABLE devices ADD COLUMN {field} VARCHAR({length}) DEFAULT ''"))
            if 'line_width' not in link_columns:
                connection.execute(text('ALTER TABLE topology_links ADD COLUMN line_width FLOAT NOT NULL DEFAULT 3'))
            if 'bandwidth_bps' not in link_columns:
                connection.execute(text('ALTER TABLE topology_links ADD COLUMN bandwidth_bps FLOAT'))
            for coordinate in ('curve_x', 'curve_y'):
                if coordinate not in link_columns:
                    connection.execute(text(f'ALTER TABLE topology_links ADD COLUMN {coordinate} FLOAT'))
            if 'tls' not in columns:
                connection.execute(text('ALTER TABLE devices ADD COLUMN tls BOOLEAN DEFAULT FALSE'))
            if 'grpc_service' not in columns:
                connection.execute(text("ALTER TABLE devices ADD COLUMN grpc_service VARCHAR(253) DEFAULT ''"))
        with self.session.begin() as db:
            defaults = {'platform_name': 'Cactix', 'interval': '30', 'retention_days': '30',
                        'cpu_threshold': '90', 'memory_threshold': '90', 'traffic_threshold': '85',
                        'admin_password': password_hash(os.getenv('CACTIX_ADMIN_PASSWORD', 'SET_LOCALLY_BEFORE_USE'))}
            for key, value in defaults.items():
                if not db.get(Setting, key):
                    db.add(Setting(key=key, value=value))
            if not db.query(Device).first():
                db.add(Device(name='本机采集器', kind='local', host='localhost', port=0))
        from builtin_templates import install_builtin_templates
        install_builtin_templates(self)

    def settings(self):
        with self.session() as db:
            return {row.key: row.value for row in db.query(Setting).all()}

    def encrypt(self, value):
        return self.cipher.encrypt(value.encode()).decode()

    def decrypt(self, value):
        return self.cipher.decrypt(value.encode()).decode() if value else ''
