# 文件名称：test_graphs.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：图形目录、持久化和停采历史验证；注意：使用隔离数据库。
import time
from fastapi.testclient import TestClient
from app import create_app
from storage import Store, Interface, Sample


def test_catalog_preferences_and_stopped_history(tmp_path):
    store = Store(data_dir=tmp_path)
    with store.session.begin() as db:
        a = Interface(device_id=1, name='selected', enabled=True)
        b = Interface(device_id=1, name='stopped', enabled=False)
        c = Interface(device_id=1, name='unselected', enabled=False)
        db.add_all([a,b,c]);db.flush()
        aid,bid,cid = a.id,b.id,c.id
        db.add(Sample(device_id=1,interface_id=bid,metric='in_bps',ts=time.time(),value=100))
    with TestClient(create_app(store,background=False)) as client:
        assert client.get('/api/graphs').status_code == 401
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        assert {g['id'] for g in client.get('/api/graphs').json()} == {aid}
        assert client.put(f'/api/graphs/{aid}',json={'title':'Core traffic','favorite':True}).status_code == 200
        assert client.put('/api/graphs/9999',json={}).status_code == 404
        assert client.put(f'/api/graphs/{aid}',json={'title':'x'*161}).status_code == 422
    reopened = Store(data_dir=tmp_path)
    with TestClient(create_app(reopened,background=False)) as client:
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        g = next(g for g in client.get('/api/graphs').json() if g['id']==aid)
        assert g['title']=='Core traffic' and g['favorite']


def test_groups_atomic_assignment_and_deletion(tmp_path):
    store = Store(data_dir=tmp_path)
    with store.session.begin() as db:
        port = Interface(device_id=1, name='port1', enabled=True)
        db.add(port); db.flush(); pid = port.id
    with TestClient(create_app(store, background=False)) as client:
        assert client.post('/api/graphs/groups', json={'name':'Core'}).status_code == 401
        client.post('/api/login', json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        assert client.post('/api/graphs/groups', json={'name':'  '}).status_code == 422
        group = client.post('/api/graphs/groups', json={'name':'Core'}).json()['id']
        assignment = {'group_id':group,'interface_ids':[pid,999999]}
        assert client.put('/api/graphs/assignment',json=assignment).status_code == 404
        assert client.get('/api/graphs').json()[0]['group_id'] == ''
        assignment['interface_ids'] = [pid]
        assert client.put('/api/graphs/assignment',json=assignment).status_code == 200
        client.put(f'/api/graphs/{pid}',json={'title':'Uplink','favorite':True})
        assert client.put(f'/api/graphs/groups/{group}',json={'name':'Access'}).status_code == 200
        assert not any(k.startswith('graph') for k in client.get('/api/settings').json())
    with TestClient(create_app(Store(data_dir=tmp_path),background=False)) as client:
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        assert client.get('/api/graphs/groups').json() == [{'id':group,'name':'Access'}]
        g = client.get('/api/graphs').json()[0]
        assert g['group_id'] == group and g['title'] == 'Uplink' and g['favorite']
        assert client.delete(f'/api/graphs/groups/{group}').status_code == 200
        g = client.get('/api/graphs').json()[0]
        assert g['group_id'] == '' and g['enabled'] and g['favorite'] and g['title']=='Uplink'
        assert client.put('/api/graphs/assignment',json=assignment).status_code == 404


def test_manual_device_metric_graphs(tmp_path):
    store=Store(data_dir=tmp_path)
    with store.session.begin() as db:
        db.add(Sample(device_id=1,metric='ping_availability',ts=time.time(),value=100))
        db.add(Sample(device_id=1,metric='cpu',ts=time.time(),value=25))
    with TestClient(create_app(store,background=False)) as client:
        assert client.get('/api/graphs/metrics/1').status_code==401
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        choices=client.get('/api/graphs/metrics/1').json()
        assert {'cpu','memory','ping_availability','ping_jitter'} <= {m['name'] for m in choices}
        assert not any(m['selected'] for m in choices)
        assert not client.get('/api/graphs').json()
        assert client.put('/api/graphs/metrics/1',json={'metrics':['cpu','ping_availability']}).status_code==200
        graphs=client.get('/api/graphs').json()
        assert {g['metric'] for g in graphs}=={'cpu','ping_availability'}
        key='metric:1:ping_availability'
        assert client.put('/api/graphs/'+key,json={'title':'设备存活率','favorite':True}).status_code==200
        group=client.post('/api/graphs/groups',json={'name':'设备健康'}).json()['id']
        assert client.put('/api/graphs/assignment',json={'interface_ids':[key],'group_id':group}).status_code==200
        assert client.put('/api/graphs/metrics/1',json={'metrics':['bogus']}).status_code==400
        assert client.get('/api/graphs/metrics/999').status_code==404
        assert client.get('/api/series?device_id=1&metric=ping_availability').json()['summary']['ping_availability']['last']==100
        assert client.put('/api/graphs/metrics/1',json={'metrics':[]}).status_code==200
        assert not client.get('/api/graphs').json()
        assert client.get('/api/series?device_id=1&metric=cpu').json()['summary']['cpu']['samples']==1
        assert client.put('/api/graphs/metrics/1',json={'metrics':['ping_availability']}).status_code==200
        graph=client.get('/api/graphs').json()[0]
        assert graph['title']=='设备存活率' and graph['favorite'] and graph['group_id']==group
