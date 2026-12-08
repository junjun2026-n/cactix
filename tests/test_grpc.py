# 文件名称：test_grpc.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：真实gRPC健康服务回归；注意：测试使用本机随机端口。
import asyncio
from concurrent.futures import ThreadPoolExecutor
import grpc
import pytest
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from collector import Collector
from storage import Store, Device, Alert, Sample


def test_grpc_health_lifecycle(tmp_path):
    server=grpc.server(ThreadPoolExecutor(max_workers=2))
    service=health.HealthServicer()
    service.set('example.Service',health_pb2.HealthCheckResponse.SERVING)
    health_pb2_grpc.add_HealthServicer_to_server(service,server)
    port=server.add_insecure_port('127.0.0.1:0')
    server.start()
    try:
        store=Store(data_dir=tmp_path)
        with store.session.begin() as db:
            device=Device(name='gRPC test',kind='grpc',host='127.0.0.1',port=port,grpc_service='example.Service')
            db.add(device);db.flush();device_id=device.id
        collector=Collector(store)
        assert asyncio.run(collector.poll(device_id))
        with store.session() as db:
            assert db.query(Sample).filter_by(device_id=device_id,metric='latency').first().value >= 0
        service.set('example.Service',health_pb2.HealthCheckResponse.NOT_SERVING)
        assert not asyncio.run(collector.poll(device_id))
        with store.session() as db:
            assert 'NOT_SERVING' in db.get(Device,device_id).error
            assert db.query(Alert).filter_by(device_id=device_id,recovered=None).count()==1
        service.set('example.Service',health_pb2.HealthCheckResponse.SERVING)
        assert asyncio.run(collector.poll(device_id))
        with store.session() as db:
            assert db.query(Alert).filter_by(device_id=device_id,recovered=None).count()==0
    finally:
        server.stop(0).wait()
