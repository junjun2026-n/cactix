# 文件名称：test_history.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：告警分页和接口指标回归；注意：使用临时数据库。
import time
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import create_app
from storage import Store, Alert, Interface, Sample


def test_series_scheduling_drift_and_real_gaps(tmp_path):
    store = Store(data_dir=tmp_path)
    base = int(time.time() // 30) * 30 - 600
    with store.session.begin() as db:
        interface = Interface(device_id=1, name='drift-test', enabled=True)
        db.add(interface)
        db.flush()
        interface_id = interface.id
        # Two valid samples 32 seconds apart straddle an otherwise empty bucket.
        # A real outage and an explicit failed sample must still break the line.
        for offset, value in [(29, 100), (61, 200), (181, 300),
                              (211, None), (241, 400)]:
            db.add(Sample(device_id=1, interface_id=interface_id,
                          metric='in_bps', ts=base + offset, value=value))
    with TestClient(create_app(store, background=False)) as client:
        client.post('/api/login', json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        with patch('app.time.time', return_value=base + 300):
            data = client.get('/api/series', params={
                'device_id': 1, 'interface_id': interface_id}).json()
        values = dict(zip(data['data'][0], data['data'][1]))
        assert values[base] == 100
        assert values[base + 30] == 150
        assert values[base + 60] == 200
        assert values[base + 90] is None
        assert values[base + 210] is None
        assert values[base + 240] == 400
        assert data['summary']['in_bps']['samples'] == 4
        assert data['summary']['in_bps']['average'] == 250


def test_history_beyond_200_and_latest_interface_rates(tmp_path):
    store = Store(data_dir=tmp_path)
    now = time.time()
    with store.session.begin() as db:
        for i in range(245):
            db.add(Alert(device_id=1, key=str(i), title=f'failure {i}', opened=now-i,
                         recovered=None if i % 2 == 0 else now))
        db.add(Alert(device_id=1, key='literal', title='100%_link', opened=now+1))
        interface = Interface(device_id=1, name='test', speed=1000, enabled=True)
        db.add(interface); db.flush(); interface_id = interface.id
        for metric, value, ts in [('in_bps', 900, now-10), ('in_bps', 300, now-1), ('out_bps', 100, now-1)]:
            db.add(Sample(device_id=1, interface_id=interface_id, metric=metric, value=value, ts=ts))
        stale = Interface(device_id=1, name='stale', speed=1000)
        db.add(stale); db.flush()
        db.add(Sample(device_id=1, interface_id=stale.id, metric='in_bps', value=999, ts=now-1000))
    with TestClient(create_app(store, background=False)) as client:
        assert client.get('/api/alert-history').status_code == 401
        client.post('/api/login', json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        data = client.get('/api/alert-history?page=13').json()
        assert data['total'] == 246 and data['pages'] == 13 and len(data['items']) == 6
        assert data['active'] == 124
        assert client.get('/api/alert-history?status=open').json()['total'] == 124
        assert client.get('/api/alert-history', params={'q':'%_'}).json()['total'] == 1
        assert client.get('/api/alert-history?page=999').json()['page'] == 13
        assert client.get('/api/alert-history?page_size=1000').status_code == 422
        rows = client.get('/api/devices/1/interfaces').json()
        row = next(r for r in rows if r['id'] == interface_id)
        assert row['in_bps'] == 300 and row['out_bps'] == 100 and row['utilization'] == 30
        assert next(r for r in rows if r['name'] == 'stale')['in_bps'] is None
        client.put(f'/api/interfaces/{interface_id}', json={'enabled':False})
        row = next(r for r in client.get('/api/devices/1/interfaces').json() if r['id'] == interface_id)
        assert row['utilization'] is None and row['in_bps'] is None
        assert client.get('/api/devices/999/interfaces').status_code == 404
        selection = f'/api/devices/1/interfaces/selection'
        assert client.put(selection, json={'interface_ids':[interface_id, 99999]}).status_code == 400
        assert client.put(selection, json={'interface_ids':[interface_id]}).json()['selected'] == 1
        rows = client.get('/api/devices/1/interfaces').json()
        assert [r['id'] for r in rows if r['enabled']] == [interface_id]
        with store.session() as db:
            assert db.query(Sample).filter_by(interface_id=interface_id).count() == 0
        assert client.put(selection, json={'interface_ids':[]}).json()['selected'] == 0
