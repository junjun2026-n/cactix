# 文件名称：test_builtin_ping.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：验证预置模板、ICMP 指标及传感器换算；注意：使用隔离数据库和模拟协议响应。
import asyncio
import json
import pytest
from types import SimpleNamespace
from fastapi.testclient import TestClient
from app import create_app
from storage import Store, Device, Sample, Setting, CollectionTemplate
from collector import Collector, SnmpClient
from builtin_templates import builtin_templates
from extensions import TemplateInput
from template_collector import bound_template, collect_template


def test_builtins_installed_and_vendor_matching(tmp_path):
    store=Store(data_dir=tmp_path)
    for template in builtin_templates():TemplateInput.model_validate(template)
    with store.session.begin() as db:
        count=db.query(CollectionTemplate).count()
        device=Device(name='core',kind='snmp',host='127.0.0.1',brand='华为',secret=store.encrypt('test'))
        db.add(device);db.flush();identifier=device.id
    assert bound_template(store,identifier)['builtin_key']=='huawei'
    reopened=Store(data_dir=tmp_path)
    with reopened.session() as db:assert db.query(CollectionTemplate).count()==count==9
    with TestClient(create_app(store,background=False)) as client:
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        template=next(t for t in client.get('/api/templates').json() if t.get('builtin_key')=='huawei')
        assert client.delete('/api/templates/'+str(template['id'])).status_code==409
        assert client.put('/api/templates/'+str(template['id']),json=template).status_code==200
        assert bound_template(store,identifier)['builtin_key']=='huawei'


def test_ping_independent_from_protocol_failure(tmp_path,monkeypatch):
    store=Store(data_dir=tmp_path)
    with store.session.begin() as db:
        device=Device(name='switch',kind='snmp',host='127.0.0.1',secret=store.encrypt('test'))
        db.add(device);db.flush();identifier=device.id
    async def ping(host):return dict(ping_availability=100,ping_loss=33.333,ping_latency=12,ping_min=10,ping_max=14,ping_jitter=4)
    async def fail(*args):raise RuntimeError('No SNMP response received before timeout')
    monkeypatch.setattr('collector.advanced_ping',ping)
    monkeypatch.setattr(Collector,'snmp_snapshot',fail)
    assert not asyncio.run(Collector(store).poll(identifier))
    with TestClient(create_app(store,background=False)) as client:
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        detail=client.get(f'/api/devices/{identifier}/detail').json()
        assert detail['statistics']['availability']==0
        assert 'SNMP 采集超时' in detail['device']['error']
        assert detail['statistics']['ping']['availability_24h']==100
        assert detail['statistics']['ping']['ping_loss']==33.333
        assert client.get(f'/api/series?device_id={identifier}&metric=ping_latency').json()['summary']['ping_latency']['last']==12
        assert any(m['name']=='ping_availability' for m in client.get(f'/api/template-samples?device_id={identifier}').json())
        assert not any(key.startswith('ping-status:') for key in client.get('/api/settings').json())
    async def denied(host):raise PermissionError('ICMP denied')
    monkeypatch.setattr('collector.advanced_ping',denied)
    with store.session.begin() as db:db.get(Setting,f'ping-status:{identifier}').value='{}'
    asyncio.run(Collector(store).poll_ping(device))
    with store.session() as db:
        latest=db.query(Sample).filter_by(device_id=identifier,metric='ping_availability').order_by(Sample.id.desc()).first()
        assert latest.value is None


def test_ping_packet_statistics(monkeypatch):
    from advanced_ping import advanced_ping
    async def response(host,**kwargs):
        assert kwargs['count']==3 and not kwargs['privileged']
        return SimpleNamespace(is_alive=False,packet_loss=1)
    monkeypatch.setattr('advanced_ping.async_ping',response)
    result=asyncio.run(advanced_ping('127.0.0.1'))
    assert result['ping_availability']==0 and result['ping_loss']==100
    assert result['ping_latency'] is None and result['ping_jitter'] is None


def test_sensor_units_and_memory_ratio(tmp_path,monkeypatch):
    async def walk(*args,**kwargs):
        column=walk.column
        data={1:{1:5,2:6,3:10,4:5},2:{1:8,2:9,3:9,4:9},3:{1:1,2:0,3:0,4:0},4:{1:12345,2:50,3:2400,4:9999},5:{1:1,2:1,3:1,4:2}}
        for index,value in data[column].items():yield None,0,0,[((1,index),value)]
    client=SnmpClient('127.0.0.1',161,'test')
    monkeypatch.setattr(client,'args',lambda:())
    def object_identity(oid):walk.column=int(oid.split('.')[-1]);return oid
    monkeypatch.setattr('collector.ObjectIdentity',object_identity)
    monkeypatch.setattr('collector.ObjectType',lambda value:value)
    monkeypatch.setattr('collector.walk_cmd',walk)
    try:result=asyncio.run(client.sensors())
    finally:client.close()
    assert result['current']==pytest.approx(1.2345) and result['power']==50 and result['fan_speed']==2400
    store=Store(data_dir=tmp_path)
    device=Device(host='127.0.0.1',port=161,secret=store.encrypt('test'))
    template=next(t for t in builtin_templates() if t['builtin_key']=='cisco')
    async def opened(self):pass
    async def values(self,oid):return [20,30] if oid.endswith('.5') else [50,100]
    async def get(self,*oids):return [100]
    async def sensors(self):return {}
    monkeypatch.setattr(SnmpClient,'open',opened)
    monkeypatch.setattr(SnmpClient,'walk_numeric',values)
    monkeypatch.setattr(SnmpClient,'get',get)
    monkeypatch.setattr(SnmpClient,'sensors',sensors)
    result=asyncio.run(collect_template(store,device,template,partial=True))
    assert result['metrics']['memory']==25
    assert 'power' in result['errors']
