# 文件名称：dialout.py | 生成日期：2026-11-27 | 修改日期：2026-11-27
# 版本信息：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：Cactix gRPC Dial-out 接收；注意：这是明确的适配器接口，厂商原生协议需要适配。
import hmac
import asyncio
import json
import os
import time
from pathlib import Path
import grpc
from pygnmi.spec.v080 import gnmi_pb2 as pb
from gnmi_collector import response_values, monitoring
from storage import Device, ProbeConfig, GnmiSnapshot

SERVICE = 'cactix.telemetry.v1.Receiver'


class Receiver:
    def __init__(self, store, collector):
        self.store, self.collector = store, collector

    async def identify(self, context, vendor=None):
        metadata = dict(context.invocation_metadata())
        try:
            device_id = int(metadata.get('device-id', '0'))
        except ValueError:
            await context.abort(grpc.StatusCode.UNAUTHENTICATED, 'Invalid device-id')
        with self.store.session() as db:
            device = db.get(Device, device_id)
            row = db.get(ProbeConfig, device_id)
            options = json.loads(self.store.decrypt(row.value)) if row else {}
            token = options.get('bearer_token', '')
            supplied = metadata.get('authorization', '')
            if not device or not device.enabled or device.kind != 'gnmi' or options.get('grpc_mode') != 'dial_out' or not token or not hmac.compare_digest(supplied, 'Bearer '+token):
                await context.abort(grpc.StatusCode.UNAUTHENTICATED, 'Device or token rejected')
            if vendor and options.get('vendor') != vendor:
                await context.abort(grpc.StatusCode.PERMISSION_DENIED, 'Device vendor mismatch')
        return device_id

    async def push(self, requests, context, config=False, vendor=None, partial=False):
        device_id = await self.identify(context, vendor)
        async for response in requests:
            await self.identify(context, vendor)
            try:
                _, raw = response_values(response)
            except (ValueError, TypeError):
                await context.abort(grpc.StatusCode.INVALID_ARGUMENT, 'Invalid telemetry payload')
            if not raw:
                continue
            if config:
                lock = self.collector.locks.setdefault(device_id, asyncio.Lock())
                async with lock:
                    with self.store.session.begin() as db:
                        saved = db.get(GnmiSnapshot, device_id)
                        data = json.loads(self.store.decrypt(saved.value)) if saved else {'collected_at':None, 'state':[], 'system':{}, 'interfaces':[], 'metrics':{}, 'models':[], 'warnings':[], 'gnmi_version':''}
                        data.update(config=raw, config_collected_at=time.time())
                        encrypted = self.store.encrypt(json.dumps(data))
                        if saved:
                            saved.value = encrypted
                        else:
                            db.add(GnmiSnapshot(device_id=device_id, collected_at=time.time(), value=encrypted))
                continue
            # Each message is a complete current-state snapshot. Incremental patches require a vendor adapter.
            values, _ = response_values(response)
            system, metrics, rows = monitoring(values)
            data = {'state':raw, 'system':system, 'metrics':metrics, 'interfaces':rows, 'config':None,
                    'collected_at':time.time(), 'models':[], 'gnmi_version':'', 'warnings':[]}
            if not await self.collector.poll(device_id, pushed_snapshot=data):
                await context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, 'Device busy or collection failed; retry snapshot')
        return pb.GetResponse()

    async def state(self, requests, context):
        return await self.push(requests, context)

    async def config(self, requests, context):
        return await self.push(requests, context, config=True)


async def start_receiver(store, collector):
    address = os.getenv('CACTIX_DIALOUT_LISTEN', '')
    if not address:
        return None
    cert, key = os.getenv('CACTIX_DIALOUT_CERT', ''), os.getenv('CACTIX_DIALOUT_KEY', '')
    if not cert or not key:
        raise RuntimeError('Dial-out receiver requires CACTIX_DIALOUT_CERT and CACTIX_DIALOUT_KEY')
    receiver = Receiver(store, collector)
    server = grpc.aio.server(options=[('grpc.max_receive_message_length',16*1024*1024), ('grpc.max_concurrent_streams',128)])
    handlers = {name: grpc.stream_unary_rpc_method_handler(method, request_deserializer=pb.GetResponse.FromString, response_serializer=pb.GetResponse.SerializeToString)
                for name, method in [('PushState',receiver.state),('PushConfig',receiver.config)]}
    server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(SERVICE,handlers),))
    from vendor_dialout import register_vendor_handlers
    register_vendor_handlers(server,receiver)
    ca = os.getenv('CACTIX_DIALOUT_CA', '')
    credentials = grpc.ssl_server_credentials([(Path(key).read_bytes(),Path(cert).read_bytes())], root_certificates=Path(ca).read_bytes() if ca else None, require_client_auth=bool(ca))
    if not server.add_secure_port(address,credentials):
        raise RuntimeError('Cannot bind Dial-out receiver')
    await server.start()
    return server
