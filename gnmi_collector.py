# 文件名称：gnmi_collector.py | 生成日期：2026-11-27 | 修改日期：2026-11-27
# 版本信息：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：只读 gNMI 配置与状态采集；注意：需要设备开放 gNMI 和相应模型权限，不执行 Set。
import json
import time
import grpc
from pygnmi.spec.v080 import gnmi_pb2 as pb, gnmi_pb2_grpc as rpc
from pygnmi.create_gnmi_path import gnmi_path_generator


def clean(name):
    return name.split(':')[-1]


def response_values(response):
    """Normalize subtree JSON and individual keyed leaf updates without losing int64 precision."""
    values = []

    def walk(path, value):
        if isinstance(value, dict):
            for key, child in value.items():
                walk(path + [(clean(key), {})], child)
        elif isinstance(value, list):
            for child in value:
                if isinstance(child, dict):
                    keys = {k: str(child[k]) for k in ('name', 'index', 'id') if k in child}
                    walk(path[:-1] + [(path[-1][0], keys)] if path else [], child)
        else:
            values.append((path, value))

    raw = []
    for notification in response.notification:
        for update in notification.update:
            path = [(clean(e.name), dict(e.key)) for e in [*notification.prefix.elem, *update.path.elem]]
            field = update.val.WhichOneof('value')
            if field in ('json_ietf_val', 'json_val'):
                value = json.loads(getattr(update.val, field))
            elif field in ('string_val', 'int_val', 'uint_val', 'bool_val', 'float_val', 'double_val'):
                value = getattr(update.val, field)
            else:
                continue
            raw.append({'path': [{'name': n, 'keys': k} for n, k in path], 'value': value,
                        'timestamp_ns': notification.timestamp})
            walk(path, value)
    return values, raw


def monitoring(values):
    interfaces, system = {}, {}
    for path, value in values:
        if not path:
            continue
        names = [n for n, _ in path]
        leaf = names[-1]
        name = next((keys.get('name') for n, keys in path if n == 'interface' and keys.get('name')), None)
        if name and 'state' in names:
            interfaces.setdefault(name, {})[leaf] = value
        elif 'system' in names and 'state' in names:
            system[leaf] = value
    rows = []
    for name, state in interfaces.items():
        incoming, outgoing = state.get('in-octets'), state.get('out-octets')
        speed = state.get('port-speed', state.get('speed', 0))
        if isinstance(speed, str) and 'SPEED_' in speed:
            label = speed.split('SPEED_')[-1]
            speed = float(label[:-2]) * {'GB': 1e9, 'MB': 1e6, 'KB': 1e3}.get(label[-2:], 0) if label[-2:] in ('GB', 'MB', 'KB') else 0
        rows.append({'name': name, 'index': int(state.get('ifindex', 0)),
                     'in': int(incoming) if incoming is not None else None,
                     'out': int(outgoing) if outgoing is not None else None,
                     'speed': float(speed or 0), 'status': str(state.get('oper-status', 'unknown')).split(':')[-1].lower(),
                     'uptime': 0})
    metrics = {}
    physical, used = system.get('physical'), system.get('used')
    if physical and used is not None and int(physical) > 0:
        metrics['memory'] = min(100, max(0, int(used) / int(physical) * 100))
    # CPU paths vary by model; only accept the explicitly reported total/instant percentage.
    for path, value in values:
        if any(n == 'cpu' and k.get('index') == 'ALL' for n, k in path) and path[-1][0] == 'instant':
            metrics['cpu'] = float(value)
    return system, metrics, rows


async def gnmi_snapshot(host, port, tls=False, **options):
    target = f'[{host}]:{port}' if ':' in host else f'{host}:{port}'
    if tls:
        pem = lambda key: options.get(key, '').encode() or None
        credentials = grpc.ssl_channel_credentials(pem('ca_pem'), pem('client_key'), pem('client_cert'))
        channel = grpc.aio.secure_channel(target, credentials, options=[('grpc.max_receive_message_length', 16 * 1024 * 1024)])
    else:
        channel = grpc.aio.insecure_channel(target, options=[('grpc.max_receive_message_length', 16 * 1024 * 1024)])
    metadata = [(k, options[k]) for k in ('username', 'password') if options.get(k)]
    if options.get('bearer_token'):
        metadata.append(('authorization', 'Bearer ' + options['bearer_token']))
    timeout = options.get('timeout', 3)
    try:
        stub = rpc.gNMIStub(channel)
        capabilities = await stub.Capabilities(pb.CapabilityRequest(), timeout=timeout, metadata=metadata)
        encoding = pb.JSON_IETF if pb.JSON_IETF in capabilities.supported_encodings else pb.JSON
        if encoding not in capabilities.supported_encodings:
            raise ValueError('gNMI device does not support JSON/JSON_IETF encoding')
        paths = options.get('state_paths') or ['/system/state', '/system/cpus', '/system/memory', '/interfaces']
        raw, errors, all_values = [], [], []
        for path in paths:
            try:
                response = await stub.Get(pb.GetRequest(path=[gnmi_path_generator(path)], type=pb.GetRequest.STATE, encoding=encoding), timeout=timeout, metadata=metadata)
                values, updates = response_values(response)
                all_values.extend(values); raw.extend(updates)
            except grpc.aio.AioRpcError as error:
                errors.append(f'STATE {path}: {error.code().name}')
        if not raw:
            raise ValueError('gNMI STATE returned no usable data: ' + '; '.join(errors))
        config = None
        try:
            response = await stub.Get(pb.GetRequest(path=[gnmi_path_generator(p) for p in options.get('config_paths', ['/'])], type=pb.GetRequest.CONFIG, encoding=encoding), timeout=timeout, metadata=metadata)
            _, config = response_values(response)
            if not config:
                errors.append('CONFIG: empty response')
                config = None
        except grpc.aio.AioRpcError as error:
            errors.append('CONFIG: ' + error.code().name)
        system, metrics, rows = monitoring(all_values)
        return {'collected_at': time.time(), 'models': [{'name': m.name, 'organization': m.organization, 'version': m.version} for m in capabilities.supported_models],
                'gnmi_version': capabilities.gNMI_version, 'system': system, 'state': raw, 'config': config,
                'warnings': errors, 'metrics': metrics, 'interfaces': rows}
    finally:
        await channel.close()
