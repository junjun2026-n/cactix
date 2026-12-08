# 文件名称：test_monitor.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：认证与采集回归；注意：使用临时数据库。
import sys
import time
import asyncio
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from storage import Store, Sample, Interface
from app import create_app
from collector import counter_rate
from collector import Collector


def test_counter_integrity():
    assert counter_rate(str(2**60), 2**60 + 100, 10) == 80
    assert counter_rate(100, 20, 10) is None
    assert counter_rate(None, 20, 10) is None
    assert counter_rate(10, 20, 1000) is None
    assert counter_rate(10, 20, 10, restarted=True) is None


def test_new_device_requires_manual_enable(tmp_path):
    store = Store(data_dir=tmp_path)
    with TestClient(create_app(store, background=False)) as client:
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        config={'name':'manual-start','kind':'tcp','host':'192.0.2.1','port':80}
        device=client.post('/api/devices',json=config).json()
        assert device['enabled'] is False
        assert client.post(f"/api/devices/{device['id']}/poll").json()['ok'] is False
        with store.session() as db:
            assert db.query(Sample).filter_by(device_id=device['id']).count()==0
        config['enabled']=True
        assert client.put(f"/api/devices/{device['id']}",json=config).json()['enabled'] is True


def test_auth_config_and_series(tmp_path):
    store = Store(data_dir=tmp_path)
    with TestClient(create_app(store, background=False)) as client:
        assert client.get('/api/devices').status_code == 401
        assert client.post('/api/login', json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'}).status_code == 200
        assert client.post('/api/devices/1/poll').json()['ok']
        assert client.get('/api/devices/1/interfaces').json()
        snmp = client.post('/api/devices', json={'name':'test','kind':'snmp','host':'127.0.0.1','community':'secret-test'}).json()
        assert 'secret' not in snmp and 'community' not in snmp
        with store.session.begin() as db:
            from storage import Device
            assert db.get(Device, snmp['id']).secret != 'secret-test'
            a=Interface(device_id=1,name='test-if');db.add(a);db.flush()
            iface_id=a.id
            db.add(Sample(device_id=1,interface_id=iface_id,metric='in_bps',ts=time.time()-5,value=1234))
        data=client.get(f'/api/series?device_id=1&interface_id={iface_id}').json()
        assert data['summary']['in_bps']['peak'] == 1234
        assert None in data['data'][1]
        assert client.post('/api/devices',json={'name':'bad','kind':'tcp','host':'http://bad'}).status_code == 422
        assert client.put('/api/password',json={'current':'SET_LOCALLY_BEFORE_USE','password':'new-password'}).status_code == 200
        assert client.get('/api/me').status_code == 401
        assert client.post('/api/login',json={'username':'admin','password':'new-password'}).status_code == 200
        cookie=client.cookies.get('cactix_session')
        client.post('/api/logout')
        client.cookies.set('cactix_session',cookie)
        assert client.get('/api/me').status_code == 401


def test_snmp_collection_and_alert_recovery(tmp_path, monkeypatch):
    from storage import Device, Alert
    from collector import SnmpClient
    store=Store(data_dir=tmp_path)
    collector=Collector(store)
    with store.session.begin() as db:
        device=Device(name='switch',kind='snmp',host='127.0.0.1',port=161,secret=store.encrypt('read-only'))
        db.add(device);db.flush();device_id=device.id
        db.add(Interface(device_id=device_id,name='port1',if_index=1,in_counter=str(2**60),out_counter=str(2**60),counter_time=time.time()-10,uptime=500))
    async def opened(self): pass
    async def get(self,*oids):
        if len(oids)==2:return ['mock switch',1000]
        return [2**60+1000,2**60+500,1000,1,0]
    monkeypatch.setattr(SnmpClient,'open',opened)
    monkeypatch.setattr(SnmpClient,'get',get)
    assert asyncio.run(collector.poll(device_id))
    with store.session() as db:
        assert db.query(Sample).filter_by(device_id=device_id,metric='latency').first().value < 1000
        assert db.query(Sample).filter_by(device_id=device_id,metric='in_bps').first().value > 0
        interface_id = db.query(Interface).filter_by(device_id=device_id).first().id
        saved_rate = db.query(Sample).filter_by(device_id=device_id,metric='in_bps').first().value
    # Reopen the database to verify switch history survives application restart.
    reopened = Store(data_dir=tmp_path)
    with TestClient(create_app(reopened, background=False)) as client:
        client.post('/api/login', json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        for hours in (1, 6, 24, 168, 720):
            response = client.get('/api/series', params={'device_id':device_id, 'interface_id':interface_id, 'hours':hours})
            assert response.status_code == 200
            chart = response.json()
            assert saved_rate in chart['data'][1]
            assert chart['summary']['in_bps']['samples'] == 1
            assert chart['summary']['in_bps']['last'] == saved_rate
            assert chart['summary']['out_bps']['peak'] > 0
        assert client.get('/api/series', params={'device_id':device_id, 'interface_id':interface_id, 'hours':2}).status_code == 400
    async def failed(self,*oids):raise TimeoutError('SNMP timeout')
    monkeypatch.setattr(SnmpClient,'get',failed)
    assert not asyncio.run(collector.poll(device_id))
    assert not asyncio.run(collector.poll(device_id))
    with store.session() as db:
        assert db.query(Alert).filter_by(device_id=device_id,recovered=None).count()==1
    monkeypatch.setattr(SnmpClient,'get',get)
    assert asyncio.run(collector.poll(device_id))
    with store.session() as db:
        assert db.query(Alert).filter_by(device_id=device_id,recovered=None).count()==0
