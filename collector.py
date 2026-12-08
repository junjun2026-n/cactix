# 文件名称：collector.py | 生成日期：2026-11-27 | 修改日期：2026-11-27
# 版本信息：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：本机、TCP、SNMP 采集和阈值告警；注意：计数器复位与采集缺口不生成虚假流量。
import asyncio
import socket
import time
import json

import psutil
import grpc
from grpc_health.v1 import health_pb2, health_pb2_grpc
from sqlalchemy import delete
from pysnmp.hlapi.v3arch.asyncio import (
    SnmpEngine, CommunityData, ContextData, ObjectType, ObjectIdentity,
    UdpTransportTarget, Udp6TransportTarget, get_cmd, walk_cmd,
)
from storage import Device, Interface, Sample, Alert, LoginSession, GnmiSnapshot, ProbeConfig, InterfacePolicy, Setting
from gnmi_collector import gnmi_snapshot
from template_collector import bound_template, collect_template
from advanced_ping import advanced_ping
from builtin_templates import PING_METRICS


def counter_rate(previous, current, elapsed, *, max_gap=180, restarted=False):
    previous = int(previous) if previous is not None else None
    if previous is None or current is None or elapsed <= 0 or elapsed > max_gap or current < previous or restarted:
        return None
    return (current - previous) * 8 / elapsed


def purge_port_history(db, interface_ids):
    """Remove only stopped port samples and graph preferences; retain interface discovery."""
    ids = list(interface_ids)
    if ids:
        db.execute(delete(Sample).where(Sample.interface_id.in_(ids)))
        db.execute(delete(Setting).where(Setting.key.in_([f'graph:{i}' for i in ids])))


class SnmpClient:
    def __init__(self, host, port, community):
        self.engine = SnmpEngine()
        self.host, self.port, self.community = host, port, community

    async def open(self):
        target_type = Udp6TransportTarget if ':' in self.host else UdpTransportTarget
        self.target = await target_type.create((self.host, self.port), timeout=1.5, retries=0)

    def args(self):
        return self.engine, CommunityData(self.community, mpModel=1), self.target, ContextData()

    async def get(self, *oids):
        error, status, index, bindings = await get_cmd(*self.args(), *(ObjectType(ObjectIdentity(oid)) for oid in oids), lookupMib=False)
        if error or status:
            raise RuntimeError(str(error or status))
        return [None if type(value).__name__ in ('NoSuchObject', 'NoSuchInstance', 'EndOfMibView') else value for _, value in bindings]

    async def interfaces(self):
        result = []
        async for error, status, index, bindings in walk_cmd(*self.args(), ObjectType(ObjectIdentity('1.3.6.1.2.1.2.2.1.2')), lexicographicMode=False, lookupMib=False, maxRows=128):
            if error or status:
                raise RuntimeError(str(error or status))
            for oid, value in bindings:
                result.append((int(oid[-1]), value.prettyPrint()))
        return result

    async def walk_numeric(self, oid):
        result=[]
        async for error,status,index,bindings in walk_cmd(*self.args(),ObjectType(ObjectIdentity(oid)),lexicographicMode=False,lookupMib=False,maxRows=256):
            if error or status:raise RuntimeError(str(error or status))
            for key,value in bindings:
                if type(value).__name__ not in ('NoSuchObject','NoSuchInstance','EndOfMibView'):
                    result.append(float(value))
        return result

    async def sensors(self):
        columns={}
        for column in (1,2,3,4,5):
            values={}
            async for error,status,index,bindings in walk_cmd(*self.args(),ObjectType(ObjectIdentity(f'1.3.6.1.2.1.99.1.1.1.{column}')),lexicographicMode=False,lookupMib=False,maxRows=256):
                if error or status:raise RuntimeError(str(error or status))
                for key,value in bindings:
                    if type(value).__name__ not in ('NoSuchObject','NoSuchInstance','EndOfMibView'):values[int(key[-1])]=int(value)
            columns[column]=values
        scales={1:-24,2:-21,3:-18,4:-15,5:-12,6:-9,7:-6,8:-3,9:0,10:3,11:6,12:9,13:12,14:15,15:18,16:21,17:24}
        names={3:'voltage',4:'voltage',5:'current',6:'power',8:'sensor_temperature',10:'fan_speed'}
        readings={}
        for index,kind in columns[1].items():
            name=names.get(kind)
            if not name or columns[5].get(index)!=1 or index not in columns[4] or columns[2].get(index) not in scales:continue
            precision=columns[3].get(index,0)
            if not -8<=precision<=9:continue
            value=columns[4][index]*10.0**(scales[columns[2][index]]-precision)
            readings.setdefault(name,[]).append(value)
        return {name:sum(values)/len(values) for name,values in readings.items()}

    def close(self):
        self.engine.close_dispatcher()


def local_snapshot():
    counters = psutil.net_io_counters(pernic=True, nowrap=False)
    stats = psutil.net_if_stats()
    interfaces = []
    for name, row in counters.items():
        stat = stats.get(name)
        interfaces.append({'name': name, 'index': 0, 'in': row.bytes_recv, 'out': row.bytes_sent,
                           'speed': max(0, stat.speed) * 1_000_000 if stat else 0,
                           'status': 'up' if stat and stat.isup else 'down', 'uptime': time.time() - psutil.boot_time()})
    return {'cpu': psutil.cpu_percent(interval=.15), 'memory': psutil.virtual_memory().percent}, interfaces


def tcp_latency(host, port):
    start = time.monotonic()
    with socket.create_connection((host, port), timeout=3):
        return (time.monotonic() - start) * 1000


async def grpc_health_latency(host, port, service='', tls=False, timeout=3, ca_pem='', client_cert='', client_key='', bearer_token=''):
    """调用标准 grpc.health.v1.Health/Check，兼容当前 gRPC 健康检查协议。"""
    target = f'[{host}]:{port}' if ':' in host else f'{host}:{port}'
    if tls:
        credentials = grpc.ssl_channel_credentials(root_certificates=ca_pem.encode() if ca_pem else None,
            certificate_chain=client_cert.encode() if client_cert else None, private_key=client_key.encode() if client_key else None)
        channel = grpc.aio.secure_channel(target, credentials)
    else:
        channel = grpc.aio.insecure_channel(target)
    try:
        stub = health_pb2_grpc.HealthStub(channel)
        start = time.monotonic()
        metadata = [('authorization', f'Bearer {bearer_token}')] if bearer_token else None
        response = await stub.Check(health_pb2.HealthCheckRequest(service=service), timeout=timeout, metadata=metadata)
        latency = (time.monotonic() - start) * 1000
        if response.status != health_pb2.HealthCheckResponse.SERVING:
            raise RuntimeError(f'gRPC health status: {health_pb2.HealthCheckResponse.ServingStatus.Name(response.status)}')
        return latency
    finally:
        await channel.close()


class Collector:
    def __init__(self, store):
        self.store = store
        self.locks = {}
        self.limit = asyncio.Semaphore(8)
        self.last_cleanup = 0

    async def snmp_snapshot(self, device, interfaces):
        client = SnmpClient(device.host, device.port, self.store.decrypt(device.secret))
        try:
            await client.open()
            response_start = time.monotonic()
            description, uptime = await client.get('1.3.6.1.2.1.1.1.0', '1.3.6.1.2.1.1.3.0')
            response_ms = (time.monotonic() - response_start) * 1000
            if description is None or uptime is None:
                raise RuntimeError('设备未返回 SNMP system 信息，请检查团体字及只读权限。')
            # Interface enumeration time scales with port count; measure one system GET.
            metrics = {'latency': response_ms}
            result = []
            for interface in interfaces:
                i = interface.if_index
                fields = await client.get(f'1.3.6.1.2.1.31.1.1.1.6.{i}', f'1.3.6.1.2.1.31.1.1.1.10.{i}',
                                          f'1.3.6.1.2.1.31.1.1.1.15.{i}', f'1.3.6.1.2.1.2.2.1.8.{i}',
                                          f'1.3.6.1.2.1.31.1.1.1.19.{i}')
                incoming, outgoing, speed, state, discontinuity = fields
                # Require HC counters: unsafe 32-bit wrap guesses create misleading high-speed charts.
                if incoming is None or outgoing is None:
                    raise RuntimeError(f'接口 {interface.name} 未提供 IF-MIB 64 位流量计数器。')
                result.append({'name': interface.name, 'index': i, 'in': int(incoming), 'out': int(outgoing),
                               'speed': int(speed or 0) * 1_000_000, 'status': 'up' if int(state or 0) == 1 else 'down',
                               'uptime': int(uptime), 'discontinuity': int(discontinuity or 0)})
            return str(description)[:2000], metrics, result
        finally:
            client.close()

    async def discover(self, device):
        if device.kind == 'local':
            _, rows = await asyncio.to_thread(local_snapshot)
            return rows
        if device.kind == 'gnmi':
            with self.store.session() as db:
                config = db.get(ProbeConfig, device.id)
                probe = json.loads(self.store.decrypt(config.value)) if config else {}
            snapshot = await asyncio.wait_for(gnmi_snapshot(device.host, device.port, device.tls, **probe), 150)
            return snapshot['interfaces']
        if device.kind != 'snmp':
            return []
        client = SnmpClient(device.host, device.port, self.store.decrypt(device.secret))
        try:
            await client.open()
            async def read_interfaces():
                limit = asyncio.Semaphore(8)
                async def read_port(index, name):
                    row = {'name': name, 'index': index, 'speed': 0, 'status': 'unknown'}
                    try:
                        async with limit:
                            state, high_speed, speed = await client.get(
                                f'1.3.6.1.2.1.2.2.1.8.{index}',
                                f'1.3.6.1.2.1.31.1.1.1.15.{index}',
                                f'1.3.6.1.2.1.2.2.1.5.{index}')
                        row['status'] = {1:'up', 2:'down', 3:'testing', 4:'unknown',
                                         5:'dormant', 6:'notPresent', 7:'lowerLayerDown'}.get(int(state or 0), 'unknown')
                        row['speed'] = int(high_speed or 0) * 1_000_000 or int(speed or 0)
                    except Exception:
                        # Partial IF-MIB access must not prevent selecting discovered ports.
                        pass
                    return row
                return await asyncio.gather(*(read_port(index, name) for index, name in await client.interfaces()))
            return await asyncio.wait_for(read_interfaces(), 60)
        finally:
            client.close()

    def alert(self, db, device_id, key, title, active, now):
        existing = db.query(Alert).filter_by(device_id=device_id, key=key, recovered=None).first()
        if active and not existing:
            db.add(Alert(device_id=device_id, key=key, title=title, opened=now))
        elif not active and existing:
            existing.recovered = now

    async def poll(self, device_id, pushed_snapshot=None):
        lock = self.locks.setdefault(device_id, asyncio.Lock())
        if lock.locked():
            return False
        async with lock, self.limit:
            with self.store.session() as db:
                device = db.get(Device, device_id)
                if not device or not device.enabled:
                    return False
                interfaces = db.query(Interface).filter_by(device_id=device_id, enabled=True).all()
            start = time.monotonic()
            now = time.time()
            await self.poll_ping(device)
            try:
                description = ''
                snapshot = None
                from storage import ProbeConfig
                with self.store.session() as config_db:
                    config = config_db.get(ProbeConfig, device.id)
                    probe = json.loads(self.store.decrypt(config.value)) if config else {}
                if pushed_snapshot is not None:
                    snapshot = pushed_snapshot
                    metrics, rows = snapshot['metrics'], snapshot['interfaces']
                elif probe.get('grpc_mode') == 'dial_out':
                    return False
                elif device.kind == 'local':
                    metrics, rows = await asyncio.to_thread(local_snapshot)
                elif device.kind == 'tcp':
                    metrics = {'latency': await asyncio.to_thread(tcp_latency, device.host, device.port)}
                    rows = []
                elif device.kind == 'http':
                    http_template=bound_template(self.store,device_id)
                    if not http_template or http_template['protocol']!='http_json':
                        raise RuntimeError('HTTP 应用需在采集模板中绑定 HTTP JSON 模板')
                    metrics=await collect_template(self.store,device,http_template,probe.get('timeout',3))
                    rows=[]
                elif device.kind == 'grpc':
                    metrics = {'latency': await grpc_health_latency(device.host, device.port, device.grpc_service, device.tls, **{k:v for k,v in probe.items() if k in ('timeout','ca_pem','client_cert','client_key','bearer_token')})}
                    rows = []
                elif device.kind == 'gnmi':
                    snapshot = await asyncio.wait_for(gnmi_snapshot(device.host, device.port, device.tls, **probe), 150)
                    metrics, rows = snapshot['metrics'], snapshot['interfaces']
                    description = str(snapshot['system'].get('hostname', 'gNMI / OpenConfig'))[:2000]
                else:
                    description, metrics, rows = await asyncio.wait_for(self.snmp_snapshot(device, interfaces), 25)
                template = bound_template(self.store, device_id)
                template_error = ''
                template_errors = {}
                if template and device.kind != 'http':
                    try:
                        result=await collect_template(self.store,device,template,probe.get('timeout',3),partial=True)
                        metrics.update(result['metrics'])
                        template_errors=result['errors']
                        template_error='; '.join(f'{k}: {v}' for k,v in template_errors.items())[:200]
                    except Exception as error:
                        template_error = str(error)[:200]
                        template_errors={item['name']:template_error for item in template['metrics'] if item.get('enabled',True)}
                now = time.time()
                latency = (time.monotonic() - start) * 1000
                settings = self.store.settings()
                with self.store.session.begin() as db:
                    current = db.get(Device, device_id)
                    if not current:
                        return False
                    current.status, current.error, current.last_poll, current.latency_ms = 'up', '', now, metrics.get('latency',latency)
                    if description:
                        current.description = description
                    if snapshot is not None:
                        saved = db.get(GnmiSnapshot, device_id)
                        # Keep last successful config if CONFIG temporarily fails; mark its original time.
                        snapshot['config_collected_at'] = snapshot['collected_at'] if snapshot['config'] is not None else None
                        if saved and snapshot['config'] is None:
                            previous = json.loads(self.store.decrypt(saved.value))
                            snapshot['config'] = previous.get('config')
                            snapshot['config_collected_at'] = previous.get('config_collected_at')
                        encrypted = self.store.encrypt(json.dumps(snapshot))
                        if saved:
                            saved.value, saved.collected_at = encrypted, now
                        else:
                            db.add(GnmiSnapshot(device_id=device_id, collected_at=now, value=encrypted))
                        self.alert(db, device_id, 'gnmi_partial', f'{device.name} gNMI 部分路径采集失败，请查看采集详情', bool(snapshot['warnings']), now)
                    self.alert(db, device_id, 'availability', f'{device.name} 采集失败', False, now)
                    self.alert(db,device_id,'template_error',f'{device.name} 模板采集失败: {template_error}',bool(template_error),now)
                    if template:
                        from storage import Setting
                        state=db.get(Setting,f'template-status:{device_id}')
                        value=json.dumps({'errors':template_errors,'ts':now})
                        if state:state.value=value
                        else:db.add(Setting(key=f'template-status:{device_id}',value=value))
                        for item in template['metrics']:
                            if not item.get('enabled',True) or item['name'] not in metrics:continue
                            threshold=item.get('threshold')
                            lower=item.get('lower_threshold')
                            self.alert(db,device_id,'template:'+item['name'],f"{device.name} / {item.get('label') or item['name']} 超出阈值范围",(threshold is not None and metrics[item['name']]>=threshold) or (lower is not None and metrics[item['name']]<=lower),now)
                    metrics.setdefault('latency', latency)
                    for failed_metric in template_errors:
                        db.add(Sample(device_id=device_id,metric=failed_metric,ts=now,value=None))
                    metrics['availability'] = 1
                    threshold = probe.get('latency_threshold',1000)
                    self.alert(db, device_id, 'latency', f'{device.name} 延迟超过 {threshold}ms', metrics['latency'] >= threshold, now)
                    for metric, value in metrics.items():
                        db.add(Sample(device_id=device_id, metric=metric, ts=now, value=value))
                        if metric in ('cpu', 'memory'):
                            threshold = float(settings[metric + '_threshold'])
                            self.alert(db, device_id, metric, f'{device.name} {metric} 超过 {threshold:g}%', value >= threshold, now)
                    for row in rows:
                        interface = db.query(Interface).filter_by(device_id=device_id, name=row['name']).first()
                        if not interface:
                            interface = Interface(device_id=device_id, name=row['name'], if_index=row['index'], enabled=device.kind == 'local', speed=row['speed'], status=row['status'])
                            db.add(interface); db.flush()
                        if not interface.enabled:
                            continue
                        interface.speed, interface.status = row['speed'], row['status']
                        if row['in'] is None or row['out'] is None:
                            interface.in_counter = interface.out_counter = interface.counter_time = None
                            for metric in ('in_bps', 'out_bps'):
                                db.add(Sample(device_id=device_id, interface_id=interface.id, metric=metric, ts=now, value=None))
                            continue
                        elapsed = now - (interface.counter_time or now)
                        restarted = (interface.uptime is not None and row['uptime'] < interface.uptime) or row.get('discontinuity', 0) > (interface.uptime or 0)
                        incoming = counter_rate(interface.in_counter, row['in'], elapsed, max_gap=int(settings['interval']) * 3, restarted=restarted)
                        outgoing = counter_rate(interface.out_counter, row['out'], elapsed, max_gap=int(settings['interval']) * 3, restarted=restarted)
                        interface.in_counter, interface.out_counter, interface.counter_time = str(row['in']), str(row['out']), now
                        interface.uptime, interface.speed, interface.status = row['uptime'], row['speed'], row['status']
                        for metric, value in [('in_bps', incoming), ('out_bps', outgoing)]:
                            db.add(Sample(device_id=device_id, interface_id=interface.id, metric=metric, ts=now, value=value))
                        if row['speed'] > 0 and incoming is not None and outgoing is not None:
                            usage = max(incoming, outgoing) / row['speed'] * 100
                            policy = db.get(InterfacePolicy, interface.id)
                            threshold = policy.threshold if policy and policy.threshold is not None else float(settings['traffic_threshold'])
                            self.alert(db, device_id, f'traffic:{interface.id}', f'{device.name} / {interface.name} 流量超过 {threshold:g}%',
                                       usage >= threshold and (policy.enabled if policy else True), now)
                return True
            except Exception as error:
                message = f'gRPC {error.code().name}' if isinstance(error, grpc.aio.AioRpcError) else str(error)
                if device.kind=='snmp' and ('No SNMP response' in message or isinstance(error, (TimeoutError, asyncio.TimeoutError))):
                    message=f'SNMP 采集超时（{device.host}:{device.port}/UDP）：请检查设备 SNMP v2c 服务、只读团体字、SNMP ACL 及 UDP 端口放行；Ping 正常不代表 SNMP 可用。'
                for key in ('password', 'bearer_token', 'client_key'):
                    if locals().get('probe', {}).get(key):
                        message = message.replace(probe[key], '[redacted]')
                with self.store.session.begin() as db:
                    current = db.get(Device, device_id)
                    if current:
                        current.status, current.last_poll, current.error = 'down', now, message[:600]
                        current.latency_ms = None
                        db.add(Sample(device_id=device_id, metric='latency', ts=now, value=None))
                        db.add(Sample(device_id=device_id, metric='availability', ts=now, value=0))
                        self.alert(db, device_id, 'availability', f'{device.name} 采集失败', True, now)
                return False

    async def poll_ping(self, device):
        from storage import Setting
        now=time.time()
        with self.store.session() as db:
            status=db.get(Setting,f'ping-status:{device.id}')
            if status and now-json.loads(status.value).get('ts',0)<int(self.store.settings()['interval']):return
        error=''
        try:
            metrics=await asyncio.wait_for(advanced_ping('127.0.0.1' if device.kind=='local' else device.host),8)
        except Exception as exc:
            error=str(exc)[:200] or type(exc).__name__
            metrics={m['name']:None for m in PING_METRICS}
        with self.store.session.begin() as db:
            if not db.get(Device,device.id):return
            for metric,value in metrics.items():db.add(Sample(device_id=device.id,metric=metric,ts=now,value=value))
            key=f'ping-status:{device.id}'
            row=db.get(Setting,key)
            value=json.dumps({'ts':now,'error':error})
            if row:row.value=value
            else:db.add(Setting(key=key,value=value))

    async def run(self):
        while True:
            settings = self.store.settings()
            now = time.time()
            with self.store.session() as db:
                ids = [d.id for d in db.query(Device).filter_by(enabled=True).all() if now - (d.last_poll or 0) >= int(settings['interval'])]
                for device_id in list(ids):
                    config = db.get(ProbeConfig, device_id)
                    probe = json.loads(self.store.decrypt(config.value)) if config else {}
                    if probe.get('grpc_mode') == 'dial_out':
                        ids.remove(device_id)
                        device = db.get(Device, device_id)
                        if device.last_poll and now-device.last_poll > int(settings['interval'])*3:
                            if device.status != 'down':
                                db.add(Sample(device_id=device_id, metric='availability', ts=now, value=0))
                            device.status, device.error = 'down', 'Dial-out 推送超时'
                            self.alert(db, device_id, 'availability', f'{device.name} Dial-out 推送超时', True, now)
                db.commit()
            await asyncio.gather(*(self.poll(device_id) for device_id in ids))
            with self.store.session() as db:
                pushed=[]
                for device in db.query(Device).filter_by(enabled=True):
                    config=db.get(ProbeConfig,device.id)
                    probe=json.loads(self.store.decrypt(config.value)) if config else {}
                    if probe.get('grpc_mode')=='dial_out':
                        sample=db.query(Sample).filter_by(device_id=device.id,metric='ping_availability').order_by(Sample.ts.desc()).first()
                        if not sample or now-sample.ts>=int(settings['interval']):pushed.append(device)
            await asyncio.gather(*(self.poll_ping(device) for device in pushed))
            if now - self.last_cleanup > 3600:
                with self.store.session.begin() as db:
                    db.execute(delete(Sample).where(Sample.ts < now - int(settings['retention_days']) * 86400))
                    db.execute(delete(LoginSession).where(LoginSession.expires < now))
                self.last_cleanup = now
            await asyncio.sleep(2)
