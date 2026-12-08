# 文件名称：app.py | 生成日期：2026-11-27 | 修改日期：2026-12-02
# 版本信息：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：监控 API、登录及网页入口；注意：使用单进程采集，公网部署需 HTTPS。
import asyncio
import hashlib
import ipaddress
import math
import secrets
import time
import json
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response, Depends, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func

from storage import Store, Device, Interface, Sample, Alert, Setting, LoginSession, ProbeConfig, GnmiSnapshot, verify_password, password_hash
from collector import Collector, purge_port_history
from topology import topology_router
from graphs import graph_router
from storage import TopologyLink, TopologyPosition
from storage import InterfacePolicy, TemplateBinding
from extensions import extension_router
from log_receiver import LogReceiver, log_router

ROOT = Path(__file__).parent


class InterfacePolicyInput(BaseModel):
    enabled: bool = True
    threshold: float | None = Field(default=None, ge=1, le=100)


class LoginInput(BaseModel):
    username: str = Field(max_length=80)
    password: str = Field(max_length=200)


class DeviceInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal['local', 'snmp', 'tcp', 'grpc', 'gnmi', 'http']
    host: str = Field(default='', max_length=253)
    port: int = Field(default=161, ge=1, le=65535)
    community: str = Field(default='', max_length=200)
    brand: str = Field(default='', max_length=80)
    model: str = Field(default='', max_length=120)
    enabled: bool = False
    tls: bool = False
    grpc_service: str = Field(default='', max_length=253)
    timeout: float = Field(default=3, ge=.5, le=25)
    latency_threshold: int = Field(default=1000, ge=1, le=60000)
    ca_pem: str = Field(default='', max_length=65536)
    client_cert: str = Field(default='', max_length=65536)
    client_key: str = Field(default='', max_length=65536)
    bearer_token: str = Field(default='', max_length=4096)
    clear_credentials: bool = False
    username: str = Field(default='', max_length=200)
    password: str = Field(default='', max_length=4096)
    state_paths: list[str] = Field(default=['/system/state', '/system/cpus', '/system/memory', '/interfaces'], min_length=1, max_length=8)
    config_paths: list[str] = Field(default=['/'], min_length=1, max_length=8)
    grpc_mode: Literal['dial_in', 'dial_out'] = 'dial_in'
    vendor: Literal['openconfig', 'huawei', 'h3c', 'cisco', 'ruijie', 'arista', 'juniper', 'nokia'] = 'openconfig'

    @field_validator('state_paths', 'config_paths')
    @classmethod
    def paths_valid(cls, paths):
        from pygnmi.create_gnmi_path import gnmi_path_generator
        for path in paths:
            if not path.startswith('/') or len(path) > 1024:
                raise ValueError('gNMI 路径必须以 / 开始且不超过 1024 字符')
            try:
                gnmi_path_generator(path)
            except Exception:
                raise ValueError('gNMI 路径格式无效')
        return paths

    @field_validator('host')
    @classmethod
    def host_valid(cls, value):
        value = value.strip()
        if not value:
            return value
        if any(c.isspace() for c in value) or any(c in value for c in '/@?#'):
            raise ValueError('只填写 IP 或域名，不包含协议和路径')
        try:
            ipaddress.ip_address(value)
        except ValueError:
            value = value.encode('idna').decode('ascii')
            if any(not part or len(part) > 63 or not part[0].isalnum() or not part[-1].isalnum() or any(not c.isalnum() and c != '-' for c in part) for part in value.split('.')):
                raise ValueError('IP 或域名格式无效')
        return value


class ConfigInput(BaseModel):
    platform_name: str = Field(min_length=1, max_length=60)
    interval: int = Field(ge=5, le=3600)
    retention_days: int = Field(ge=1, le=365)
    cpu_threshold: int = Field(ge=1, le=100)
    memory_threshold: int = Field(ge=1, le=100)
    traffic_threshold: int = Field(ge=1, le=100)


class PasswordInput(BaseModel):
    current: str = Field(max_length=200)
    password: str = Field(min_length=8, max_length=200)


class SwitchInput(BaseModel):
    enabled: bool


class InterfaceSelection(BaseModel):
    interface_ids: list[int] = Field(max_length=4096)


def device_json(device):
    return {key: getattr(device, key) for key in ('id', 'name', 'kind', 'host', 'port', 'enabled', 'tls', 'grpc_service', 'brand', 'model', 'description', 'status', 'last_poll', 'error', 'latency_ms')}


PROBE_FIELDS = {'timeout', 'latency_threshold', 'ca_pem', 'client_cert', 'client_key', 'bearer_token', 'clear_credentials', 'username', 'password', 'state_paths', 'config_paths', 'grpc_mode', 'vendor'}


def save_probe(db, store, device_id, data):
    row = db.get(ProbeConfig, device_id)
    values = json.loads(store.decrypt(row.value)) if row else {}
    if data.clear_credentials:
        values = {}
    values.update(timeout=data.timeout, latency_threshold=data.latency_threshold)
    values.update(state_paths=data.state_paths, config_paths=data.config_paths)
    values['grpc_mode'] = data.grpc_mode
    values['vendor'] = data.vendor
    if data.grpc_mode == 'dial_out' and data.kind != 'gnmi':
        raise HTTPException(400, 'Dial-out 请使用 gNMI / Telemetry 采集类型')
    for key in ('ca_pem', 'client_cert', 'client_key', 'bearer_token', 'username', 'password'):
        if getattr(data, key):
            values[key] = getattr(data, key)
    if data.grpc_mode == 'dial_out' and (not data.tls or not values.get('bearer_token')):
        raise HTTPException(400, 'Dial-out 要求启用 TLS 并配置设备专用 Bearer 令牌')
    if bool(values.get('client_cert')) != bool(values.get('client_key')):
        raise HTTPException(400, '客户端证书与私钥必须同时配置')
    if data.kind in ('grpc', 'gnmi') and not data.tls and any(values.get(k) for k in ('ca_pem','client_cert','client_key','bearer_token', 'username', 'password')):
        raise HTTPException(400, '证书或认证令牌要求启用 TLS')
    encrypted = store.encrypt(json.dumps(values))
    if row:
        row.value = encrypted
    else:
        db.add(ProbeConfig(device_id=device_id, value=encrypted))


def create_app(store=None, background=True):
    store = store or Store()
    collector = Collector(store)
    log_receiver = LogReceiver(store)
    failures = {}

    @asynccontextmanager
    async def lifespan(app):
        with store.session.begin() as db:
            purge_port_history(db, [i[0] for i in db.query(Interface.id).filter_by(enabled=False)])
        from dialout import start_receiver
        receiver = await start_receiver(store, collector)
        with suppress(OSError):
            await log_receiver.start()
        task = asyncio.create_task(collector.run()) if background else None
        yield
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if receiver:
            await receiver.stop(3)
        await log_receiver.stop(shutdown=True)
        store.engine.dispose()

    app = FastAPI(title='Cactix 简化监控', version='v0.261115', lifespan=lifespan)
    app.state.store, app.state.collector = store, collector

    @app.middleware('http')
    async def security(request, call_next):
        if request.url.path.startswith('/api/') and request.method not in ('GET', 'HEAD', 'OPTIONS'):
            origin = request.headers.get('origin')
            if origin and urlsplit(origin).netloc.lower() != request.headers.get('host', '').lower():
                return Response('Cross-origin write denied', status_code=403)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    def authorized(request: Request):
        token = request.cookies.get('cactix_session', '')
        digest = hashlib.sha256(token.encode()).hexdigest()
        with store.session() as db:
            session = db.get(LoginSession, digest)
            if not session or session.expires < time.time():
                raise HTTPException(401, '请先登录')

    auth = [Depends(authorized)]
    app.include_router(topology_router(store, authorized))
    app.include_router(graph_router(store, authorized))
    app.include_router(extension_router(store, authorized))
    app.include_router(log_router(store, authorized, log_receiver))

    @app.get('/')
    def index():
        return FileResponse(ROOT / 'static/ui/index.html', headers={'Cache-Control': 'no-cache'})

    @app.get('/health')
    def health():
        return {'status': 'ok', 'version': 'v0.261115'}

    @app.post('/api/login')
    def login(data: LoginInput, request: Request, response: Response):
        key = request.client.host if request.client else 'local'
        now = time.time()
        for address in list(failures):
            if now - failures[address][0] > 300:
                failures.pop(address)
        window, count = failures.get(key, (now, 0))
        if count >= 10:
            raise HTTPException(429, '登录尝试过多，请 5 分钟后重试')
        if data.username != 'admin' or not verify_password(data.password, store.settings()['admin_password']):
            failures[key] = (window, count + 1)
            raise HTTPException(401, '用户名或密码错误')
        failures.pop(key, None)
        token = secrets.token_urlsafe(32)
        with store.session.begin() as db:
            db.add(LoginSession(token_hash=hashlib.sha256(token.encode()).hexdigest(), expires=now + 43200))
        response.set_cookie('cactix_session', token, max_age=43200, httponly=True, samesite='strict', secure=request.url.scheme == 'https')
        return {'username': 'admin'}

    @app.get('/api/me', dependencies=auth)
    def me():
        return {'username': 'admin'}

    @app.post('/api/logout')
    def logout(request: Request, response: Response):
        digest = hashlib.sha256(request.cookies.get('cactix_session', '').encode()).hexdigest()
        with store.session.begin() as db:
            db.execute(delete(LoginSession).where(LoginSession.token_hash == digest))
        response.delete_cookie('cactix_session')
        return {'ok': True}

    @app.get('/api/settings', dependencies=auth)
    def settings():
        return {k: v for k, v in store.settings().items()
                if k != 'admin_password' and k not in ('billing','syslog') and not k.startswith(('graph:', 'graph-group:', 'topology-node:', 'template-status:', 'ping-status:'))}

    @app.put('/api/settings', dependencies=auth)
    def save_settings(data: ConfigInput):
        with store.session.begin() as db:
            for key, value in data.model_dump().items():
                db.get(Setting, key).value = str(value)
        return settings()

    @app.put('/api/password', dependencies=auth)
    def password(data: PasswordInput, response: Response):
        if not verify_password(data.current, store.settings()['admin_password']):
            raise HTTPException(400, '当前密码错误')
        with store.session.begin() as db:
            db.get(Setting, 'admin_password').value = password_hash(data.password)
            db.execute(delete(LoginSession))
        response.delete_cookie('cactix_session')
        return {'ok': True}

    @app.get('/api/devices', dependencies=auth)
    def devices():
        with store.session() as db:
            return [device_json(row) for row in db.query(Device).order_by(Device.id).all()]

    @app.post('/api/devices', dependencies=auth)
    def add_device(data: DeviceInput):
        if data.kind != 'local' and not data.host:
            raise HTTPException(400, '请填写设备 IP 或域名')
        if data.kind == 'snmp' and not data.community:
            raise HTTPException(400, '请填写只读 SNMP v2c 团体字')
        with store.session.begin() as db:
            if db.query(Device).count() >= 128:
                raise HTTPException(400, '单采集器最多管理 128 台设备')
            if data.kind == 'local' and db.query(Device).filter_by(kind='local').first():
                raise HTTPException(400, '本机采集器已存在')
            device = Device(**data.model_dump(exclude={'community'} | PROBE_FIELDS), secret=store.encrypt(data.community) if data.community else '')
            db.add(device); db.flush()
            save_probe(db, store, device.id, data)
            return device_json(device)

    @app.put('/api/devices/{device_id}', dependencies=auth)
    async def edit_device(device_id: int, data: DeviceInput):
        lock = collector.locks.setdefault(device_id, asyncio.Lock())
        async with lock:
            with store.session.begin() as db:
                device = db.get(Device, device_id)
                if not device:
                    raise HTTPException(404, '设备不存在')
                if device.kind != data.kind:
                    raise HTTPException(400, '修改设备时不能更换采集类型')
                if device.kind != 'local' and not data.host:
                    raise HTTPException(400, '请填写设备地址')
                reset = device.host != data.host or device.port != data.port
                for key, value in data.model_dump(exclude={'community'} | PROBE_FIELDS).items():
                    setattr(device, key, value)
                if data.community:
                    device.secret = store.encrypt(data.community)
                save_probe(db, store, device_id, data)
                device.last_poll = 0
                if reset:
                    for interface in db.query(Interface).filter_by(device_id=device_id):
                        interface.in_counter = interface.out_counter = interface.counter_time = None
                return device_json(device)

    @app.delete('/api/devices/{device_id}', dependencies=auth)
    async def remove(device_id: int):
        lock = collector.locks.setdefault(device_id, asyncio.Lock())
        async with lock:
            with store.session.begin() as db:
                if not db.get(Device, device_id):
                    raise HTTPException(404, '设备不存在')
                port_ids = db.query(Interface.id).filter_by(device_id=device_id)
                db.execute(delete(InterfacePolicy).where(InterfacePolicy.interface_id.in_(port_ids)))
                for model in (Interface, Sample, Alert, ProbeConfig, GnmiSnapshot, TemplateBinding):
                    db.execute(delete(model).where(model.device_id == device_id))
                db.execute(delete(TopologyLink).where((TopologyLink.source == device_id) | (TopologyLink.target == device_id)))
                db.execute(delete(TopologyPosition).where(TopologyPosition.device_id == device_id))
                db.execute(delete(Setting).where(Setting.key.in_([f'topology-node:{device_id}',f'template-status:{device_id}',f'ping-status:{device_id}'])))
                db.execute(delete(Setting).where(Setting.key.like(f'graph:metric:{device_id}:%')))
                db.delete(db.get(Device, device_id))
        return {'ok': True}

    @app.get('/api/devices/{device_id}/detail', dependencies=auth)
    def device_detail(device_id: int):
        with store.session() as db:
            device = db.get(Device, device_id)
            if not device:
                raise HTTPException(404, '设备不存在')
            config = db.get(ProbeConfig, device_id)
            values = json.loads(store.decrypt(config.value)) if config else {}
            probe = {k: values.get(k, default) for k, default in [('timeout',3),('latency_threshold',1000)]}
            probe.update({f'has_{k}': bool(values.get(k)) for k in ('ca_pem','client_cert','client_key','bearer_token','password')})
            probe.update({k: values.get(k, default) for k, default in [('vendor','openconfig'),('grpc_mode','dial_in'),('username',''),('state_paths',['/system/state','/system/cpus','/system/memory','/interfaces']),('config_paths',['/'])]})
            samples = db.query(Sample.value).filter(Sample.device_id == device_id, Sample.metric == 'availability', Sample.ts >= time.time()-86400).all()
            latencies = sorted(v for (v,) in db.query(Sample.value).filter(Sample.device_id == device_id, Sample.metric == 'latency', Sample.ts >= time.time()-86400).all() if v is not None)
            ping_samples=db.query(Sample).filter(Sample.device_id==device_id,Sample.metric=='ping_availability',Sample.ts>=time.time()-86400).all()
            ping_values=[s.value for s in ping_samples if s.value is not None]
            latest_ping={}
            for metric in ('ping_availability','ping_loss','ping_latency','ping_min','ping_max','ping_jitter'):
                sample=db.query(Sample).filter_by(device_id=device_id,metric=metric).order_by(Sample.ts.desc()).first()
                latest_ping[metric]=sample.value if sample and sample.ts>=time.time()-int(store.settings()['interval'])*3 else None
            ping_status=db.get(Setting,f'ping-status:{device_id}')
            return {'device':device_json(device), 'probe':probe, 'statistics':{
                'checks':len(samples), 'availability':100*sum(v for (v,) in samples)/len(samples) if samples else None,
                'p95_ms':latencies[max(0,math.ceil(len(latencies)*.95)-1)] if latencies else None,
                'ping':dict(latest_ping,availability_24h=sum(ping_values)/len(ping_values) if ping_values else None,
                            checks=len(ping_values),unknown_checks=len(ping_samples)-len(ping_values),
                            error=json.loads(ping_status.value).get('error','') if ping_status else ''),
                'stale':not device.last_poll or time.time()-device.last_poll>int(store.settings()['interval'])*3}}

    @app.get('/api/devices/{device_id}/gnmi', dependencies=auth)
    def gnmi_detail(device_id: int):
        with store.session() as db:
            if not db.get(Device, device_id):
                raise HTTPException(404, '设备不存在')
            row = db.get(GnmiSnapshot, device_id)
            if not row:
                raise HTTPException(404, '尚无 gNMI 数据，请先执行采集')
            return json.loads(store.decrypt(row.value))

    @app.post('/api/devices/{device_id}/poll', dependencies=auth)
    async def poll(device_id: int):
        with store.session() as db:
            if not db.get(Device, device_id):
                raise HTTPException(404, '设备不存在')
            config = db.get(ProbeConfig, device_id)
            values = json.loads(store.decrypt(config.value)) if config else {}
            if values.get('grpc_mode') == 'dial_out':
                raise HTTPException(400, 'Dial-out 由交换机主动推送，请在设备上配置采集器地址；不能主动轮询')
        ok=await collector.poll(device_id)
        with store.session() as db:
            current=db.get(Device,device_id)
            return {'ok':ok,'error':current.error if current and not ok else ''}

    @app.post('/api/devices/{device_id}/discover', dependencies=auth)
    async def discover(device_id: int):
        lock = collector.locks.setdefault(device_id, asyncio.Lock())
        async with lock:
            with store.session() as db:
                device = db.get(Device, device_id)
                if not device:
                    raise HTTPException(404, '设备不存在')
                config = db.get(ProbeConfig, device_id)
                values = json.loads(store.decrypt(config.value)) if config else {}
                if values.get('grpc_mode') == 'dial_out':
                    raise HTTPException(400, 'Dial-out 的接口通过设备主动推送发现，无需主动发现')
            try:
                async with collector.limit:
                    rows = await collector.discover(device)
            except Exception:
                raise HTTPException(400, '接口发现失败，请检查 SNMP/gNMI 地址、端口、凭据、模型路径及只读权限')
            with store.session.begin() as db:
                for row in rows:
                    interface = db.query(Interface).filter_by(device_id=device_id, name=row['name']).first()
                    if not interface:
                        db.add(Interface(device_id=device_id, name=row['name'], if_index=row['index'], speed=row['speed'], status=row['status'], enabled=device.kind == 'local'))
                    else:
                        if interface.if_index != row['index']:
                            interface.in_counter = interface.out_counter = interface.counter_time = None
                        interface.if_index = row['index']
                        interface.speed = row['speed']
                        interface.status = row['status']
            return {'found': len(rows)}

    @app.get('/api/devices/{device_id}/interfaces', dependencies=auth)
    def interfaces(device_id: int):
        with store.session() as db:
            if not db.get(Device, device_id):
                raise HTTPException(404, '设备不存在')
            cutoff = time.time() - int(store.settings()['interval']) * 3
            latest = db.query(func.max(Sample.id).label('id')).filter(
                Sample.device_id == device_id, Sample.ts >= cutoff,
                Sample.metric.in_(['in_bps', 'out_bps'])).group_by(Sample.interface_id, Sample.metric).subquery()
            rates = {(s.interface_id, s.metric): s.value for s in db.query(Sample).join(latest, Sample.id == latest.c.id)}
            result = []
            policies = {p.interface_id:p for p in db.query(InterfacePolicy).join(Interface, Interface.id == InterfacePolicy.interface_id).filter(Interface.device_id == device_id)}
            default_threshold = float(store.settings()['traffic_threshold'])
            for row in db.query(Interface).filter_by(device_id=device_id).all():
                item = {key: getattr(row, key) for key in ('id', 'name', 'if_index', 'speed', 'enabled', 'status')}
                item.update({key: rates.get((row.id, key)) if row.enabled else None for key in ('in_bps', 'out_bps')})
                available = [item[key] for key in ('in_bps', 'out_bps') if item[key] is not None]
                item['utilization'] = max(available) / row.speed * 100 if available and row.speed > 0 else None
                policy = policies.get(row.id)
                item['alert_enabled'] = policy.enabled if policy else True
                item['alert_threshold'] = policy.threshold if policy else None
                item['effective_threshold'] = policy.threshold if policy and policy.threshold is not None else default_threshold
                result.append(item)
            return result

    @app.put('/api/devices/{device_id}/interfaces/selection', dependencies=auth)
    async def select_interfaces(device_id: int, data: InterfaceSelection):
        async with collector.locks.setdefault(device_id, asyncio.Lock()):
            with store.session.begin() as db:
                if not db.get(Device, device_id):
                    raise HTTPException(404, '设备不存在')
                rows = db.query(Interface).filter_by(device_id=device_id).all()
                chosen = set(data.interface_ids)
                if not chosen.issubset({row.id for row in rows}):
                    raise HTTPException(400, '所选接口不属于此设备')
                for row in rows:
                    enabled = row.id in chosen
                    if row.enabled != enabled:
                        row.enabled = enabled
                        row.counter_time = row.in_counter = row.out_counter = None
                        if not enabled:
                            collector.alert(db, device_id, f'traffic:{row.id}', '', False, time.time())
                purge_port_history(db, [row.id for row in rows if not row.enabled])
        return {'ok': True, 'selected': len(chosen)}

    @app.put('/api/interfaces/{interface_id}/policy', dependencies=auth)
    async def interface_policy(interface_id: int, data: InterfacePolicyInput):
        with store.session() as db:
            interface = db.get(Interface, interface_id)
            if not interface:
                raise HTTPException(404, '接口不存在')
            device_id = interface.device_id
        async with collector.locks.setdefault(device_id, asyncio.Lock()):
            with store.session.begin() as db:
                interface = db.get(Interface, interface_id)
                if not interface:
                    raise HTTPException(404, '接口不存在')
                policy = db.get(InterfacePolicy, interface_id)
                if not policy:
                    policy = InterfacePolicy(interface_id=interface_id)
                    db.add(policy)
                policy.enabled, policy.threshold = data.enabled, data.threshold
                if not data.enabled:
                    collector.alert(db, device_id, f'traffic:{interface_id}', '', False, time.time())
        return {'ok': True}

    @app.put('/api/interfaces/{interface_id}', dependencies=auth)
    async def toggle_interface(interface_id: int, data: SwitchInput):
        with store.session() as db:
            interface = db.get(Interface, interface_id)
            if not interface:
                raise HTTPException(404, '接口不存在')
            device_id = interface.device_id
        async with collector.locks.setdefault(device_id, asyncio.Lock()):
            with store.session.begin() as db:
                interface = db.get(Interface, interface_id)
                if not interface:
                    raise HTTPException(404, '接口不存在')
                interface.enabled = data.enabled
                interface.counter_time = interface.in_counter = interface.out_counter = None
                if not data.enabled:
                    purge_port_history(db, [interface_id])
                    collector.alert(db, device_id, f'traffic:{interface_id}', '', False, time.time())
        return {'ok': True}

    @app.get('/api/series', dependencies=auth)
    def series(device_id: int, metric: str = 'traffic', interface_id: int = 0, hours: int = 1):
        if hours not in (1, 6, 24, 168, 720):
            raise HTTPException(400, '时间范围支持 1、6、24、168、720 小时')
        if metric not in ('traffic','cpu','memory','latency','availability','ping_availability','ping_loss','ping_latency','ping_min','ping_max','ping_jitter'):
            from template_collector import bound_template
            template=bound_template(store,device_id)
            if not template or (metric not in [m['name'] for m in template['metrics']] and not (template.get('standard_sensors') and metric in ('current','power','fan_speed','voltage','sensor_temperature'))):
                raise HTTPException(400,'采集项不属于当前设备模板')
        now = time.time(); start = now - hours * 3600
        interval = int(store.settings()['interval'])
        bucket = max(interval, math.ceil(hours * 3600 / 900))
        metrics = ['in_bps', 'out_bps'] if metric == 'traffic' else [metric]
        with store.session() as db:
            if not db.get(Device, device_id):
                raise HTTPException(404, '设备不存在')
            if metric == 'traffic' and not db.query(Interface).filter_by(device_id=device_id, id=interface_id).first():
                return {'data': [[], [], []], 'metric': metric, 'bucket_seconds': bucket, 'summary': {}}
            group = func.floor(Sample.ts / bucket)
            query = db.query(group.label('bucket'), Sample.metric, func.avg(Sample.value), func.max(Sample.value), func.min(Sample.ts), func.max(Sample.ts)).filter(Sample.device_id == device_id, Sample.ts >= start, Sample.ts <= now, Sample.metric.in_(metrics))
            if metric == 'traffic':
                query = query.filter(Sample.interface_id == interface_id)
            rows = query.group_by(group, Sample.metric).all()
            statistics = query.with_entities(Sample.metric, func.count(Sample.value), func.avg(Sample.value), func.max(Sample.ts)).group_by(Sample.metric).all()
            latest = {}
            for key in metrics:
                sample = query.with_entities(Sample.ts, Sample.value).filter(Sample.metric == key).order_by(Sample.ts.desc(), Sample.id.desc()).first()
                latest[key] = sample
        mapped = {(int(b), key): value for b, key, value, peak, first_ts, last_ts in rows}
        # Bridge only empty grid cells caused by normal scheduling drift. Explicit
        # failed samples and gaps exceeding 1.5 polling intervals remain breaks.
        for key in metrics:
            samples = sorted((int(b), value, first_ts, last_ts)
                             for b, metric_key, value, peak, first_ts, last_ts in rows if metric_key == key)
            for left, right in zip(samples, samples[1:]):
                if left[1] is None or right[1] is None or right[2] - left[3] > interval * 1.5:
                    continue
                for tick in range(left[0] + 1, right[0]):
                    fraction = (tick - left[0]) / (right[0] - left[0])
                    mapped[tick, key] = left[1] + (right[1] - left[1]) * fraction
        # Keep leading/trailing empty cells and genuine collection outages visible.
        ticks = list(range(int(start // bucket), int(now // bucket) + 1))
        values = [[mapped.get((tick, key)) for tick in ticks] for key in metrics]
        summary = {}
        for index, key in enumerate(metrics):
            stats = next((s for s in statistics if s[0] == key), None)
            sample = latest[key]
            summary[key] = {'last': sample[1] if sample and now - sample[0] <= interval * 3 else None, 'average': stats[2] if stats else None,
                            'samples': stats[1] if stats else 0, 'last_sample_at': sample[0] if sample else None,
                            'peak': max((peak for _, m, _, peak, _, _ in rows if m == key and peak is not None), default=None)}
        return {'data': [[tick * bucket for tick in ticks], *values], 'metric': metric, 'bucket_seconds': bucket, 'summary': summary}

    @app.get('/api/alerts', dependencies=auth)
    def alerts():
        with store.session() as db:
            return [{key: getattr(row, key) for key in ('id', 'device_id', 'title', 'opened', 'recovered', 'acknowledged')} for row in db.query(Alert).order_by(Alert.opened.desc()).limit(200)]

    @app.get('/api/alert-history', dependencies=auth)
    def alert_history(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                      status: Literal['all', 'open', 'recovered'] = 'all', q: str = Query('', max_length=240)):
        with store.session() as db:
            query = db.query(Alert)
            if status == 'open':
                query = query.filter(Alert.recovered.is_(None))
            elif status == 'recovered':
                query = query.filter(Alert.recovered.is_not(None))
            if q.strip():
                query = query.filter(Alert.title.contains(q.strip(), autoescape=True))
            total = query.count()
            pages = max(1, math.ceil(total / page_size))
            page = min(page, pages)
            rows = query.order_by(Alert.opened.desc(), Alert.id.desc()).offset((page-1)*page_size).limit(page_size).all()
            return {'items': [{key: getattr(row, key) for key in ('id', 'device_id', 'title', 'opened', 'recovered', 'acknowledged')} for row in rows],
                    'total': total, 'page': page, 'pages': pages,
                    'active': db.query(Alert).filter(Alert.recovered.is_(None)).count()}

    @app.post('/api/alerts/{alert_id}/ack', dependencies=auth)
    def ack(alert_id: int):
        with store.session.begin() as db:
            row = db.get(Alert, alert_id)
            if not row:
                raise HTTPException(404, '告警不存在')
            row.acknowledged = True
        return {'ok': True}

    app.mount('/static', StaticFiles(directory=ROOT / 'static'), name='static')
    return app
