# 文件名称：test_port_discovery.py | 生成/修改日期：2026-11-30 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：验证接口发现、未知端口建图及停采清理；注意：使用隔离数据库。
import asyncio
import time
from fastapi.testclient import TestClient
from app import create_app
from collector import Collector
from storage import Store, Device, Interface, Sample, Setting


def test_discovery_reads_real_state_and_speed(tmp_path, monkeypatch):
    class Client:
        def __init__(self, *args): pass
        async def open(self): pass
        async def interfaces(self): return [(1,'port1'), (2,'port2'), (3,'port3')]
        async def get(self, *oids):
            if oids[0].endswith('.3'): raise RuntimeError('restricted MIB')
            return [1,10000,4294967295] if oids[0].endswith('.1') else [2,None,100000000]
        def close(self): pass
    monkeypatch.setattr('collector.SnmpClient',Client)
    store=Store(data_dir=tmp_path)
    device=Device(kind='snmp',host='127.0.0.1',port=161,secret=store.encrypt('test'))
    rows=asyncio.run(Collector(store).discover(device))
    assert [(r['status'],r['speed']) for r in rows]==[('up',10000000000),('down',100000000),('unknown',0)]


def test_unknown_port_graph_and_precise_stop_cleanup(tmp_path):
    store=Store(data_dir=tmp_path)
    app=create_app(store,background=False)
    async def discover(device):
        return [dict(name='port1',index=1,speed=1000000000,status='up')]
    app.state.collector.discover=discover
    with TestClient(app) as client:
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        with store.session.begin() as db:
            a=Interface(device_id=1,name='port1',status='unknown',enabled=False)
            b=Interface(device_id=1,name='port2',status='up',enabled=True)
            db.add_all([a,b]);db.flush();aid,bid=a.id,b.id
        assert client.put('/api/devices/1/interfaces/selection',json={'interface_ids':[aid,bid]}).status_code==200
        assert {g['id'] for g in client.get('/api/graphs').json()}=={aid,bid}
        assert client.post('/api/devices/1/discover').status_code==200
        row=next(r for r in client.get('/api/devices/1/interfaces').json() if r['id']==aid)
        assert row['status']=='up' and row['speed']==1000000000
        with store.session.begin() as db:
            for identifier in (aid,bid):
                db.add(Sample(device_id=1,interface_id=identifier,metric='in_bps',ts=time.time(),value=123))
                db.add(Setting(key=f'graph:{identifier}',value='{"title":"keep"}'))
            db.add(Sample(device_id=1,metric='cpu',ts=time.time(),value=10))
        assert client.put('/api/devices/1/interfaces/selection',json={'interface_ids':[bid]}).status_code==200
        assert {g['id'] for g in client.get('/api/graphs').json()}=={bid}
        with store.session() as db:
            assert db.query(Sample).filter_by(interface_id=aid).count()==0
            assert db.get(Setting,f'graph:{aid}') is None
            assert db.query(Sample).filter_by(interface_id=bid).count()==1
            assert db.get(Setting,f'graph:{bid}') is not None
            assert db.query(Sample).filter_by(metric='cpu').count()==1
            assert db.get(Interface,aid).counter_time is None
        assert client.put(f'/api/interfaces/{bid}',json={'enabled':False}).status_code==200
        with store.session() as db:
            assert db.query(Sample).filter_by(interface_id=bid).count()==0
            assert db.get(Setting,f'graph:{bid}') is None
