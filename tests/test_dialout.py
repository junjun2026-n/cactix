# 文件名称：test_dialout.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：Dial-out TLS 推送及认证测试；注意：使用临时证书和数据库。
import asyncio
import datetime
import json
import grpc
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from pygnmi.spec.v080 import gnmi_pb2 as pb
from storage import Store, Device, ProbeConfig, GnmiSnapshot, Interface
from collector import Collector
from dialout import start_receiver, SERVICE
from fastapi.testclient import TestClient
from app import create_app


def test_vendor_json_envelope():
    from vendor_dialout import Envelope, decode_json
    from gnmi_collector import response_values
    message=Envelope(req_id=7,data=json.dumps({'encoding_path':'interfaces/interface',
        'data_json':{'content':[{'keys':{'name':'eth1'},'content':{'state':{'oper-status':'UP'}}}]}}).encode())
    parsed=Envelope.FromString(message.SerializeToString())
    assert parsed.req_id==7
    values,raw=response_values(decode_json(parsed.data))
    assert values[0][1]=='UP' and raw[0]['path'][-1]['keys']['name']=='eth1'


def test_dialout_tls_state_config_and_auth(tmp_path, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537,key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=1))
        .not_valid_after(now+datetime.timedelta(days=1)).add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')]),False).sign(key,hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    (tmp_path/'server.pem').write_bytes(pem)
    (tmp_path/'server.key').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    # Reserve a temporary local port for the TLS listener.
    import socket
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    monkeypatch.setenv('CACTIX_DIALOUT_LISTEN', f'127.0.0.1:{port}')
    monkeypatch.setenv('CACTIX_DIALOUT_CERT', str(tmp_path/'server.pem'))
    monkeypatch.setenv('CACTIX_DIALOUT_KEY', str(tmp_path/'server.key'))
    store = Store(data_dir=tmp_path/'data')
    with store.session.begin() as db:
        device=Device(name='pushing-switch',kind='gnmi',host='localhost',port=57400,tls=True)
        db.add(device);db.flush();device_id=device.id
        db.add(ProbeConfig(device_id=device_id,value=store.encrypt(json.dumps({'grpc_mode':'dial_out','bearer_token':'test-token'}))))

    async def scenario():
        collector=Collector(store)
        server=await start_receiver(store,collector)
        channel=grpc.aio.secure_channel(f'localhost:{port}',grpc.ssl_channel_credentials(pem))
        async def stream(payload):
            yield pb.GetResponse(notification=[pb.Notification(update=[pb.Update(val=pb.TypedValue(json_ietf_val=json.dumps(payload).encode()))])])
        def call(method):
            return channel.stream_unary('/'+SERVICE+'/'+method,request_serializer=pb.GetResponse.SerializeToString,response_deserializer=pb.GetResponse.FromString)
        metadata=[('device-id',str(device_id)),('authorization','Bearer test-token')]
        try:
            try:
                await call('PushState')(stream({'test':1}),metadata=[('device-id',str(device_id))],timeout=3)
                assert False,'must reject wrong token'
            except grpc.aio.AioRpcError as error:
                assert error.code()==grpc.StatusCode.UNAUTHENTICATED
            await call('PushConfig')(stream({'system':{'config':{'hostname':'switch-a'}}}),metadata=metadata,timeout=3)
            await call('PushState')(stream({'interfaces':{'interface':[{'name':'eth1','state':{'oper-status':'UP','counters':{'in-octets':100,'out-octets':200}}}]}}),metadata=metadata,timeout=3)
            assert not await collector.poll(device_id), 'Dial-out must not initiate an outbound connection'
            with store.session() as db:
                data=json.loads(store.decrypt(db.get(GnmiSnapshot,device_id).value))
                assert data['config'] and data['config_collected_at'] and data['state']
                assert db.query(Interface).filter_by(device_id=device_id).one().status=='up'
                assert db.get(Device,device_id).status=='up'
        finally:
            await channel.close()
            await server.stop(0)
    asyncio.run(scenario())
    monkeypatch.delenv('CACTIX_DIALOUT_LISTEN')
    with TestClient(create_app(store,False)) as client:
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        assert client.get(f'/api/devices/{device_id}/detail').json()['probe']['grpc_mode']=='dial_out'
        assert client.post(f'/api/devices/{device_id}/poll').status_code==400
        assert client.post(f'/api/devices/{device_id}/discover').status_code==400
