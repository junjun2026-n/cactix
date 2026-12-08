# 文件名称：test_interface_policy.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：独立阈值、告警恢复和继承验证；注意：隔离数据库及模拟采集。
import asyncio
import time
from fastapi.testclient import TestClient
from app import create_app
from collector import Collector
from storage import Store, Interface, InterfacePolicy, Alert


def test_interface_policy_collection_and_recovery(tmp_path, monkeypatch):
    store=Store(data_dir=tmp_path)
    with store.session.begin() as db:
        port=Interface(device_id=1,name='test-port',enabled=True,speed=1000)
        db.add(port);db.flush();pid=port.id
    # 60% utilization is above the custom 50% threshold, below the default 85%.
    import collector as module
    def snapshot():
        return {},[{'name':'test-port','index':1,'speed':1000,'status':'up',
                    'in':750,'out':0,'uptime':100}]
    monkeypatch.setattr(module,'local_snapshot',snapshot)
    def poll():
        with store.session.begin() as db:
            port=db.get(Interface,pid);port.in_counter='0';port.out_counter='0'
            port.counter_time=time.time()-10;port.uptime=90
        assert asyncio.run(Collector(store).poll(1))
    with TestClient(create_app(store,background=False)) as client:
        url=f'/api/interfaces/{pid}/policy'
        assert client.put(url,json={'threshold':50}).status_code==401
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        assert client.put(url,json={'threshold':101}).status_code==422
        assert client.put('/api/interfaces/9999/policy',json={}).status_code==404
        assert client.put(url,json={'threshold':50}).status_code==200
        poll()
        with store.session() as db:
            assert db.query(Alert).filter_by(key=f'traffic:{pid}',recovered=None).count()==1
        assert client.put(url,json={'enabled':False,'threshold':50}).status_code==200
        poll()
        with store.session() as db:
            assert db.query(Alert).filter_by(key=f'traffic:{pid}',recovered=None).count()==0
            assert db.get(Interface,pid).enabled
        assert client.put(url,json={'enabled':True,'threshold':None}).status_code==200
        poll()
        row=next(r for r in client.get('/api/devices/1/interfaces').json() if r['id']==pid)
        assert row['alert_threshold'] is None and row['effective_threshold']==85
        with store.session() as db:
            assert db.query(Alert).filter_by(key=f'traffic:{pid}',recovered=None).count()==0
    with Store(data_dir=tmp_path).session() as db:
        assert db.get(InterfacePolicy,pid).threshold is None
