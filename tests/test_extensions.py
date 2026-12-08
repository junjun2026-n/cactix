# 文件名称：test_extensions.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：验证计费、模板真实采集、日志收取及数据库配置；注意：仅使用隔离数据库和回环网络。
import asyncio
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from fastapi.testclient import TestClient
from app import create_app
from collector import Collector
from extensions import percentile95
from storage import Store, Interface, Sample, Device, TopologyLink


def login(client):
    assert client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'}).status_code==200


def test_billing_and_database(tmp_path):
    store=Store(data_dir=tmp_path)
    start=time.time()-10000
    with store.session.begin() as db:
        port=Interface(device_id=1,name='billing',enabled=True);db.add(port);db.flush();pid=port.id
        stopped=Interface(device_id=1,name='stopped',enabled=False);db.add(stopped);db.flush();stopped_id=stopped.id
        for i in range(20):
            for metric in ('in_bps','out_bps'):
                db.add(Sample(device_id=1,interface_id=pid,metric=metric,ts=start+i*60+1,value=(i+1)*1e6 if metric=='in_bps' else 1e6))
    with TestClient(create_app(store,background=False)) as c:
        assert c.get('/api/database').status_code==401
        login(c)
        assert c.put('/api/billing',json={'interface_id':stopped_id}).status_code==400
        assert c.put('/api/billing',json={'interface_id':pid,'bucket_minutes':1,'price_per_mbps':2}).status_code==200
        report=c.get(f'/api/billing/report?start={start}&end={start+1200}').json()
        assert report['p95_bps']==19e6 and report['discarded']==1
        assert report['estimated_amount']==38 and report['coverage']==100
        report=c.get(f'/api/billing/report?start={start}&end={start+1260}').json()
        assert report['coverage']<100 and not report['complete']
        assert c.get('/api/billing/report?start=nan&end=10').status_code==400
        with store.session.begin() as db:
            db.get(Interface,pid).enabled=False
        assert c.put('/api/billing',json={'interface_id':pid}).status_code==400
        assert c.get('/api/billing').json()['price_per_mbps']==2
        config={'type':'sqlite','file':'new.db'}
        assert c.post('/api/database/initialize',json=config).status_code==200
        assert c.put('/api/database',json=config).status_code==200
        assert c.get('/api/database').json()['restart_required']
        assert c.put('/api/database',json={'type':'sqlite','file':'../bad.db'}).status_code==400
        assert c.post('/api/database/test',json={'type':'postgresql'}).status_code==400
        assert not (tmp_path/'database.enc').read_bytes().startswith(b'{')
    switched=Store(data_dir=tmp_path)
    assert switched.url.endswith('new.db')
    switched.engine.dispose()
    assert percentile95([]) is None


def test_per_port_billing_graphs(tmp_path):
    store=Store(data_dir=tmp_path)
    start=1800000000
    with store.session.begin() as db:
        first=Interface(device_id=1,name='first',enabled=True)
        second=Interface(device_id=1,name='second',enabled=True)
        stopped=Interface(device_id=1,name='stopped',enabled=False)
        db.add_all([first,second,stopped]);db.flush()
        first_id,second_id,stopped_id=first.id,second.id,stopped.id
        for index in range(20):
            for metric,value in [('in_bps',(index+1)*1e6),('out_bps',1e6)]:
                db.add(Sample(device_id=1,interface_id=first_id,metric=metric,ts=start+index*60+1,value=value))
    with TestClient(create_app(store,background=False)) as client:
        login(client)
        assert client.put('/api/billing/graphs',json={'interface_id':stopped_id}).status_code==400
        for port in [first_id,second_id]:
            assert client.put('/api/billing/graphs',json={'interface_id':port,'bucket_minutes':1}).status_code==200
        assert len(client.get('/api/billing/graphs').json())==2
        report=client.get(f'/api/billing/report?interface_id={first_id}&start={start}&end={start+1260}').json()
        assert report['p95_bps']==19e6 and report['estimated_amount'] is None
        assert report['data'][1][-1] is None and report['data'][2]==[19e6]*21
        assert report['valid_buckets']==20 and report['discarded']==1
        assert client.put('/api/billing/graphs',json={'interface_id':second_id,'direction':'out','bucket_minutes':5}).status_code==200
        assert len(client.get('/api/billing/graphs').json())==2
        catalog=client.get('/api/graphs').json()
        assert next(graph for graph in catalog if graph['id']==second_id)['billing']['direction']=='out'
        assert client.delete(f'/api/billing/graphs/{first_id}').status_code==200
        assert len(client.get('/api/billing/graphs').json())==1
        assert client.get(f'/api/billing/report?interface_id={first_id}&start={start}&end={start+1200}').status_code==400
        assert client.get(f'/api/series?device_id=1&interface_id={first_id}&metric=traffic&hours=720').status_code==200
        with store.session.begin() as db:
            db.get(Interface,second_id).enabled=False
        assert client.get('/api/billing/graphs').json()==[]


def test_template_collection_http(tmp_path):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200);self.end_headers();self.wfile.write(b'{"connections":{"active":42}}')
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    store=Store(data_dir=tmp_path)
    try:
        with TestClient(create_app(store,background=False)) as c:
            login(c)
            d=c.post('/api/devices',json={'name':'app','kind':'http','host':'127.0.0.1','port':server.server_port,'enabled':True}).json()
            template={'name':'app-json','protocol':'http_json','category':'application','path':'/metrics.json','metrics':[{'name':'connections','path':'connections.active','scale':2,'threshold':80}]}
            response=c.post('/api/templates',json=template);assert response.status_code==200,response.text
            tid=response.json()['id']
            assert c.put(f"/api/devices/{d['id']}/template",json={'template_id':tid}).status_code==200
            assert c.post(f"/api/devices/{d['id']}/poll").json()['ok']
            values=c.get(f"/api/template-samples?device_id={d['id']}").json()
            assert values[0]['value']==84
            assert any('connections' in a['title'] for a in c.get('/api/alert-history').json()['items'])
            assert c.delete(f'/api/templates/{tid}').status_code==409
            assert c.post('/api/templates',json={**template,'metrics':[{'name':'availability','path':'a'}]}).status_code==422
            assert c.delete(f"/api/devices/{d['id']}").status_code==200
            assert c.delete(f'/api/templates/{tid}').status_code==200
    finally:
        server.shutdown();server.server_close();thread.join()


def wait_logs(c,count):
    for _ in range(60):
        data=c.get('/api/device-logs').json()
        if data['total']>=count:return data
        time.sleep(.05)
    raise AssertionError('syslog not received')


def test_syslog_udp_tcp_and_alerts(tmp_path):
    with TestClient(create_app(Store(data_dir=tmp_path),background=False)) as c:
        login(c)
        for index,protocol in enumerate(('udp','tcp'),1):
            sock_type=socket.SOCK_DGRAM if protocol=='udp' else socket.SOCK_STREAM
            with socket.socket(type=sock_type) as reserve:
                reserve.bind(('127.0.0.1',0));port=reserve.getsockname()[1]
            config={'enabled':True,'host':'127.0.0.1','port':port,'protocol':protocol,'allowed_sources':['127.0.0.1/32']}
            response=c.put('/api/syslog',json=config);assert response.status_code==200,response.text
            with socket.socket(type=sock_type) as sock:
                message=b'<11>device test log'
                if protocol=='udp':sock.sendto(message,('127.0.0.1',port))
                else:
                    sock.connect(('127.0.0.1',port));sock.sendall(str(len(message)).encode()+b' '+message)
            data=wait_logs(c,index)
            assert data['items'][0]['source']=='127.0.0.1' and data['items'][0]['severity']==3
        assert len([a for a in c.get('/api/alert-history').json()['items'] if 'Syslog' in a['title']])==1
        assert c.put('/api/syslog',json={'enabled':False}).status_code==200
        assert not c.get('/api/syslog').json()['listening']


def test_topology_target_endpoint_direction(tmp_path):
    store=Store(data_dir=tmp_path)
    with store.session.begin() as db:
        d=Device(name='target',kind='tcp',host='127.0.0.1',port=80,last_poll=time.time());db.add(d);db.flush()
        interface=Interface(device_id=d.id,name='target-port',enabled=True,counter_time=time.time());db.add(interface);db.flush()
        db.add(TopologyLink(source=1,target=d.id,target_interface=interface.id))
        for metric,value in [('in_bps',100),('out_bps',200)]:
            db.add(Sample(device_id=d.id,interface_id=interface.id,metric=metric,ts=time.time(),value=value))
    with TestClient(create_app(store,background=False)) as c:
        login(c);link=c.get('/api/topology').json()['links'][0]
        assert link['forward_bps']==100 and link['reverse_bps']==200


def test_topology_appearance(tmp_path):
    store=Store(data_dir=tmp_path)
    with TestClient(create_app(store,background=False)) as c:
        url='/api/topology/nodes/1/appearance'
        assert c.put(url,json={}).status_code==401
        login(c)
        assert c.get(url).json()['graphic']=='auto'
        data={'display_name':'核心设备','graphic':'router','notes':'机房一号'}
        assert c.put(url,json=data).status_code==200
        assert c.get(url).json()==data
        node=c.get('/api/topology').json()['nodes'][0]
        assert all(node[k]==v for k,v in data.items())
        assert node['name']=='本机采集器'
        assert c.put(url,json={**data,'graphic':'invalid'}).status_code==422
        assert c.put('/api/topology/nodes/999/appearance',json={}).status_code==404
        assert not any(k.startswith('topology-node:') for k in c.get('/api/settings').json())


def test_manual_topology_nodes(tmp_path):
    store=Store(data_dir=tmp_path)
    with TestClient(create_app(store,background=False)) as c:
        login(c)
        data={'name':'机房站点','graphic':'site','notes':'拓扑示意'}
        response=c.post('/api/topology/manual-nodes',json=data)
        assert response.status_code==200,response.text
        node_id=response.json()['id']
        assert node_id<0
        assert c.put('/api/topology/positions',json=[{'device_id':node_id,'x':320,'y':200}]).status_code==200
        link={'source':node_id,'target':1}
        assert c.post('/api/topology/links',json=link).status_code==200
        assert c.post('/api/topology/links',json={**link,'source_interface':999}).status_code==400
        assert c.put(f'/api/topology/manual-nodes/{node_id}',json={**data,'name':'核心机房'}).status_code==200
        topology=c.get('/api/topology').json()
        node=next(n for n in topology['nodes'] if n['id']==node_id)
        assert node['name']=='核心机房' and node['kind']=='manual' and node['x']==320
        assert c.get('/api/devices').json()
        assert c.delete(f'/api/topology/manual-nodes/{node_id}').status_code==200
        assert not c.get('/api/topology').json()['links']
        assert c.delete('/api/topology/manual-nodes/1').status_code==404
        assert c.post('/api/topology/manual-nodes',json={'name':'  '}).status_code==422


def test_topology_link_capacity(tmp_path):
    store=Store(data_dir=tmp_path)
    with store.session.begin() as db:
        target=Device(name='target',kind='tcp',host='127.0.0.1',port=80)
        db.add(target);db.flush();target_id=target.id
        port=Interface(device_id=1,name='uplink',speed=1e9,enabled=True,counter_time=time.time())
        db.add(port);db.flush();port_id=port.id
        for metric,value in [('in_bps',25e6),('out_bps',50e6)]:
            db.add(Sample(device_id=1,interface_id=port_id,metric=metric,ts=time.time(),value=value))
    with TestClient(create_app(store,background=False)) as c:
        login(c)
        data={'source':1,'target':target_id,'source_interface':port_id}
        response=c.post('/api/topology/links',json=data)
        assert response.status_code==200,response.text
        url='/api/topology/links/'+str(response.json()['id'])
        link=c.get('/api/topology').json()['links'][0]
        assert link['line_width']==3 and link['bandwidth_bps'] is None
        assert link['effective_bandwidth_bps']==1e9 and link['utilization']==5
        assert c.put(url,json={**data,'line_width':6,'bandwidth_bps':100e6}).status_code==200
        link=c.get('/api/topology').json()['links'][0]
        assert link['line_width']==6 and link['bandwidth_bps']==100e6
        assert link['utilization']==50 and link['forward_bps']==50e6
        for invalid in ({'line_width':0},{'line_width':13},{'bandwidth_bps':0},{'bandwidth_bps':-1}):
            assert c.put(url,json={**data,**invalid}).status_code==422
        assert c.put(url,json={**data,'source_interface':None,'bandwidth_bps':100e6}).status_code==200
        link=c.get('/api/topology').json()['links'][0]
        assert link['effective_bandwidth_bps']==100e6 and link['utilization'] is None
        assert link['forward_bps'] is None
        assert c.put(url+'/curve',json={'curve_x':80,'curve_y':-160}).status_code==200
        link=c.get('/api/topology').json()['links'][0]
        assert (link['curve_x'],link['curve_y'])==(80,-160)
        assert c.put(url,json=data).status_code==200
        assert c.get('/api/topology').json()['links'][0]['curve_y']==-160
        assert c.put(url+'/curve',json={'curve_y':100001}).status_code==422
        assert c.put('/api/topology/links/999999/curve',json={}).status_code==404
        assert c.put(url+'/curve',json={}).status_code==200
        assert c.get('/api/topology').json()['links'][0]['curve_y'] is None


def test_snmp_brand_templates(tmp_path,monkeypatch):
    from collector import SnmpClient
    from template_collector import bound_template
    store=Store(data_dir=tmp_path)
    calls=[]
    async def open_client(self):pass
    async def get(self,*oids):
        calls.extend(oids)
        return [None if o.endswith('.99') else 42 for o in oids]
    async def walk(self,oid):return [100,200]
    async def snapshot(self,device,interfaces):return 'test',{},[]
    monkeypatch.setattr(SnmpClient,'open',open_client)
    monkeypatch.setattr(SnmpClient,'get',get)
    monkeypatch.setattr(SnmpClient,'walk_numeric',walk)
    monkeypatch.setattr(Collector,'snmp_snapshot',snapshot)
    with TestClient(create_app(store,background=False)) as c:
        login(c)
        device=c.post('/api/devices',json={'name':'switch','kind':'snmp','host':'192.0.2.1','community':'test','brand':'Huawei','model':'S7703','enabled':True}).json()
        did=device['id']
        assert device['brand']=='Huawei'
        template={'name':'Huawei hardware','protocol':'snmp','brand':'huawei','auto_match':True,'metrics':[
            {'name':'cpu','label':'CPU','oid':'1.3.6.1.4.1.1','unit':'%','threshold':40},
            {'name':'power','label':'Power','oid':'1.3.6.1.4.1.2','method':'walk','aggregation':'sum','scale':.1,'unit':'W'},
            {'name':'fan','oid':'1.3.6.1.4.1.99'},
            {'name':'disabled','oid':'1.3.6.1.4.1.5','enabled':False}]}
        response=c.post('/api/templates',json=template);assert response.status_code==200,response.text
        tid=response.json()['id']
        assert bound_template(store,did)['id']==tid
        assert c.get(f'/api/devices/{did}/template').json()['automatic']
        probe=c.post('/api/template-probe',json={'device_id':did,'template':template}).json()
        assert probe['metrics']=={'cpu':42,'power':30}
        assert 'fan' in probe['errors'] and '1.3.6.1.4.1.5' not in calls
        assert c.post(f'/api/devices/{did}/poll').json()['ok']
        samples={m['name']:m for m in c.get(f'/api/template-samples?device_id={did}').json()}
        assert samples['cpu']['value']==42 and samples['power']['value']==30
        assert samples['fan']['error'] and samples['fan']['value'] is None
        assert c.get(f'/api/series?device_id={did}&metric=power').json()['summary']['power']['last']==30
        assert c.get(f'/api/series?device_id={did}&metric=not_valid').status_code==400
        assert any('CPU' in a['title'] for a in c.get('/api/alert-history').json()['items'])
        specific={**template,'name':'model','model':'S7703','metrics':[template['metrics'][0]]}
        sid=c.post('/api/templates',json=specific).json()['id']
        assert bound_template(store,did)['id']==sid
        c.put(f'/api/devices/{did}/template',json={'template_id':tid})
        assert bound_template(store,did)['id']==tid
        template['metrics'][0]['scale']=.5
        assert c.put(f'/api/templates/{tid}',json=template).status_code==200
        assert c.post(f'/api/devices/{did}/poll').json()['ok']
        assert c.get(f'/api/template-samples?device_id={did}').json()[0]['value']==21
        c.put(f'/api/devices/{did}/template',json={'template_id':None})
        assert bound_template(store,did)['id']==sid
