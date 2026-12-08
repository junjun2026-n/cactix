# 文件名称：test_probe_security.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：认证配置与TLS真实联调；注意：密钥仅在测试中临时生成。
import asyncio
import datetime
from concurrent.futures import ThreadPoolExecutor
import grpc
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from app import create_app
from collector import grpc_health_latency
from storage import Store, ProbeConfig


def test_probe_config_privacy(tmp_path):
    store=Store(data_dir=tmp_path)
    with TestClient(create_app(store,False)) as client:
        client.post('/api/login',json={'username':'admin','password':'SET_LOCALLY_BEFORE_USE'})
        data={'name':'secured','kind':'grpc','host':'localhost','port':50051,'tls':True,'bearer_token':'private-token','timeout':5}
        response=client.post('/api/devices',json=data)
        assert response.status_code==200
        device_id=response.json()['id']
        details=client.get(f'/api/devices/{device_id}/detail')
        assert 'private-token' not in details.text
        assert details.json()['probe']['has_bearer_token']
        with store.session() as db:
            assert 'private-token' not in db.get(ProbeConfig,device_id).value
        data['bearer_token']=''
        assert client.put(f'/api/devices/{device_id}',json=data).status_code==200
        assert client.get(f'/api/devices/{device_id}/detail').json()['probe']['has_bearer_token']
        data['tls']=False
        assert client.put(f'/api/devices/{device_id}',json=data).status_code==400
        data['clear_credentials']=True
        assert client.put(f'/api/devices/{device_id}',json=data).status_code==200


def test_real_mutual_tls_and_bearer():
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    subject=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'localhost')])
    now=datetime.datetime.now(datetime.timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=1))
          .not_valid_after(now+datetime.timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True,path_length=None),critical=True)
          .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')]),critical=False).sign(key,hashes.SHA256()))
    pem=cert.public_bytes(serialization.Encoding.PEM)
    private=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
    class AuthHealth(health.HealthServicer):
        def Check(self,request,context):
            if dict(context.invocation_metadata()).get('authorization')!='Bearer test-token':
                context.abort(grpc.StatusCode.UNAUTHENTICATED,'token required')
            return super().Check(request,context)
    server=grpc.server(ThreadPoolExecutor(max_workers=2));service=AuthHealth();service.set('',health_pb2.HealthCheckResponse.SERVING)
    health_pb2_grpc.add_HealthServicer_to_server(service,server)
    credentials=grpc.ssl_server_credentials([(private,pem)],root_certificates=pem,require_client_auth=True)
    port=server.add_secure_port('localhost:0',credentials);server.start()
    try:
        elapsed=asyncio.run(grpc_health_latency('localhost',port,tls=True,ca_pem=pem.decode(),client_cert=pem.decode(),client_key=private.decode(),bearer_token='test-token'))
        assert elapsed>=0
        try:
            asyncio.run(grpc_health_latency('localhost',port,tls=True,ca_pem=pem.decode(),client_cert=pem.decode(),client_key=private.decode(),bearer_token='wrong'))
            assert False,'Invalid credentials must fail'
        except grpc.aio.AioRpcError as error:
            assert error.code()==grpc.StatusCode.UNAUTHENTICATED
    finally:
        server.stop(0).wait()
