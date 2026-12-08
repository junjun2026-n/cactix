# 文件名称：test_gnmi.py | 生成日期：2026-11-27 | 修改日期：2026-11-27
# 版本信息：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：真实 gRPC 通道模拟交换机回归；注意：不连接生产交换机。
import asyncio
import json
import sys
import time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import grpc
from fastapi.testclient import TestClient
from pygnmi.spec.v080 import gnmi_pb2 as pb, gnmi_pb2_grpc as rpc
from pygnmi.create_gnmi_path import gnmi_path_generator
from collector import Collector
from gnmi_collector import response_values, monitoring
from storage import Store, Device, Interface, Sample, GnmiSnapshot, ProbeConfig, Alert
from app import create_app


def test_gnmi_keyed_leaf_and_namespaces():
    response = pb.GetResponse(notification=[pb.Notification(
        prefix=gnmi_path_generator('/interfaces/interface[name=eth1]/state'),
        update=[pb.Update(path=gnmi_path_generator('/counters/in-octets'), val=pb.TypedValue(uint_val=2**60+3)),
                pb.Update(path=gnmi_path_generator('/counters/out-octets'), val=pb.TypedValue(uint_val=2**60+7))])])
    values, raw = response_values(response)
    _, _, rows = monitoring(values)
    assert rows[0]['in'] == 2**60+3
    assert rows[0]['name'] == 'eth1'
    assert raw


def test_gnmi_collection_config_partial_failure_and_rates(tmp_path):
    store = Store(data_dir=tmp_path)
    calls = []

    class Switch(rpc.gNMIServicer):
        counter = 2**60
        config_denied = False

        async def Capabilities(self, request, context):
            return pb.CapabilityResponse(gNMI_version='0.8.0', supported_encodings=[pb.JSON_IETF],
                supported_models=[pb.ModelData(name='openconfig-interfaces', version='3.0')])

        async def Get(self, request, context):
            calls.append(request.type)
            if request.type == pb.GetRequest.CONFIG:
                if self.config_denied:
                    await context.abort(grpc.StatusCode.PERMISSION_DENIED, 'no config read permission')
                payload = {'system': {'config': {'hostname': 'test-switch', 'secret': 'config-secret'}}}
            else:
                payload = {'openconfig-system:system': {'state': {'hostname': 'test-switch'}},
                    'openconfig-interfaces:interfaces': {'interface': [{'name': 'eth1', 'state': {'oper-status': 'UP',
                      'counters': {'in-octets': str(self.counter), 'out-octets': str(self.counter+100)}},
                      'ethernet': {'state': {'port-speed': 'openconfig-if-ethernet:SPEED_10GB'}}}]}}
            return pb.GetResponse(notification=[pb.Notification(timestamp=time.time_ns(), update=[
                pb.Update(val=pb.TypedValue(json_ietf_val=json.dumps(payload).encode()))])])

    async def scenario():
        server = grpc.aio.server()
        switch = Switch()
        rpc.add_gNMIServicer_to_server(switch, server)
        port = server.add_insecure_port('127.0.0.1:0')
        await server.start()
        try:
            with store.session.begin() as db:
                device = Device(name='switch', kind='gnmi', host='127.0.0.1', port=port)
                db.add(device);db.flush();device_id=device.id
            collector = Collector(store)
            assert await collector.poll(device_id)
            with store.session.begin() as db:
                interface = db.query(Interface).filter_by(device_id=device_id).one()
                assert interface.status == 'up' and interface.speed == 10e9
                assert not interface.enabled and interface.in_counter is None
                interface.enabled = True
                interface.in_counter = interface.out_counter = str(2**60)
                interface.counter_time = time.time()-10
                saved = db.get(GnmiSnapshot, device_id)
                assert 'config-secret' not in saved.value
                assert json.loads(store.decrypt(saved.value))['config']
                original_time = json.loads(store.decrypt(saved.value))['config_collected_at']
            switch.counter += 1000
            switch.config_denied = True
            assert await collector.poll(device_id)
            with store.session() as db:
                assert db.query(Sample).filter_by(device_id=device_id, metric='in_bps').order_by(Sample.id.desc()).first().value > 0
                saved = json.loads(store.decrypt(db.get(GnmiSnapshot, device_id).value))
                assert saved['config_collected_at'] == original_time
                assert saved['warnings'] == ['CONFIG: PERMISSION_DENIED']
                assert db.query(Alert).filter_by(device_id=device_id,key='gnmi_partial',recovered=None).count() == 1
            switch.config_denied = False
            assert await collector.poll(device_id)
            assert set(calls) == {pb.GetRequest.STATE, pb.GetRequest.CONFIG}
            return device_id
        finally:
            await server.stop(None)

    device_id = asyncio.run(scenario())
    with TestClient(create_app(store, background=False)) as client:
        url = f'/api/devices/{device_id}/gnmi'
        assert client.get(url).status_code == 401
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        assert client.get(url).json()['config']
        data = {'name':'secure-switch','host':'localhost','kind':'gnmi','port':57400,'username':'readonly','password':'test-password'}
        assert client.post('/api/devices',json=data).status_code == 400
        data['tls'] = True
        added = client.post('/api/devices',json=data)
        assert added.status_code == 200
        new_id = added.json()['id']
        assert 'password' not in added.text
        with store.session() as db:
            assert 'test-password' not in db.get(ProbeConfig,new_id).value
        client.delete(f'/api/devices/{device_id}')
        with store.session() as db:
            assert db.get(GnmiSnapshot,device_id) is None
