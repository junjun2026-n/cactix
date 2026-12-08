# 文件名称：test_topology.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：拓扑权限、关系校验与布局回归；注意：仅使用临时数据库。
import time
from fastapi.testclient import TestClient
from app import create_app
from storage import Store, Device, Interface, Sample


def test_topology_relationships_layout_and_cleanup(tmp_path):
    store = Store(data_dir=tmp_path)
    with store.session.begin() as db:
        target = Device(name='switch', kind='tcp', host='127.0.0.1', port=22)
        db.add(target); db.flush(); target_id = target.id
        port = Interface(device_id=1, name='eth0', speed=1000, status='up', counter_time=time.time())
        db.add(port); db.flush(); port_id = port.id
        db.add(Sample(device_id=1, interface_id=port_id, metric='in_bps', ts=time.time(), value=100))
    with TestClient(create_app(store, background=False)) as client:
        assert client.get('/api/topology').status_code == 401
        assert client.post('/api/topology/links', json={'source':1,'target':target_id}).status_code == 401
        client.post('/api/login', json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        assert client.get('/api/topology').json()['links'] == []
        data = {'source':1, 'target':target_id, 'source_interface':port_id,'label':'uplink'}
        link_id = client.post('/api/topology/links', json=data).json()['id']
        assert client.post('/api/topology/links', json=data).status_code == 409
        assert client.post('/api/topology/links', json={'source':target_id,'target':1,'target_interface':port_id}).status_code == 409
        assert client.post('/api/topology/links', json={'source':1,'target':1}).status_code == 422
        assert client.post('/api/topology/links', json={'source':1,'target':target_id,'target_interface':port_id}).status_code == 400
        assert client.put('/api/topology/positions', json=[{'device_id':1,'x':42,'y':55}]).status_code == 200
        graph = client.get('/api/topology').json()
        assert graph['nodes'][0]['x'] == 42
        assert graph['links'][0]['in_bps'] == 100 and graph['links'][0]['utilization'] == 10
        assert graph['links'][0]['status'] == 'up'
        assert client.put('/api/topology/links/'+str(link_id), json={**data,'label':'changed'}).status_code == 200
        assert client.get('/api/topology').json()['links'][0]['label'] == 'changed'
        client.put(f'/api/interfaces/{port_id}', json={'enabled':False})
        assert client.get('/api/topology').json()['links'][0]['in_bps'] is None
        assert client.put('/api/topology/links/'+str(link_id), json=data).status_code == 400
        assert client.post('/api/topology/links', json=data).status_code == 400
        assert client.post('/api/topology/links', json={'source':target_id,'target':1,'target_interface':port_id}).status_code == 400
        client.put(f'/api/interfaces/{port_id}', json={'enabled':True})
        assert client.delete('/api/topology/links/'+str(link_id)).status_code == 200
        assert client.delete('/api/topology/links/'+str(link_id)).status_code == 404
        client.post('/api/topology/links', json=data)
        client.delete(f'/api/devices/{target_id}')
        assert client.get('/api/topology').json()['links'] == []
        assert client.put('/api/topology/positions', json=[{'device_id':999,'x':0,'y':0}]).status_code == 404
