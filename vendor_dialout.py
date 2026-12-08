# 文件名称：vendor_dialout.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：华为/Cisco Dial-out JSON信封适配；注意：不猜测GPB厂商字段编号，未知二进制明确拒绝。
import json
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from pygnmi.spec.v080 import gnmi_pb2 as pb
from pygnmi.create_gnmi_path import gnmi_path_generator
import grpc


def envelope_type():
    file = descriptor_pb2.FileDescriptorProto(name='cactix_vendor_dialout.proto', package='cactix.vendor', syntax='proto3')
    message = file.message_type.add(name='Envelope')
    for number, name, kind in [(1,'req_id',3),(2,'data',12),(3,'errors',9)]:
        message.field.add(name=name,number=number,type=kind,label=1)
    pool=descriptor_pool.DescriptorPool();pool.Add(file)
    return message_factory.GetMessageClass(pool.FindMessageTypeByName('cactix.vendor.Envelope'))


Envelope = envelope_type()
ENDPOINTS = [('huawei_dialout.gRPCMdtDialout','dataPublish','huawei'),
             ('mdt_dialout.gRPCMdtDialout','MdtDialout','cisco')]


def decode_json(payload):
    data=json.loads(payload)
    if not isinstance(data,dict):
        raise ValueError('Telemetry must be an object')
    # Cisco JSON-IETF telemetry uses encoding_path and data_json.content.
    path=data.get('encoding_path',data.get('sensor_path',''))
    content=data.get('data_json',data.get('data',data))
    if isinstance(content,str):
        content=json.loads(content)
    if isinstance(content,dict) and 'content' in content:
        content=content['content']
    if isinstance(content,list):
        updates=[]
        for item in content:
            if not isinstance(item,dict):
                raise ValueError('Invalid telemetry row')
            value=item.get('content',item)
            current=gnmi_path_generator('/'+path.lstrip('/')) if path else pb.Path()
            keys=item.get('keys',{})
            if keys and current.elem:
                current.elem[-1].key.update({str(k):str(v) for k,v in keys.items()})
            updates.append(pb.Update(path=current,val=pb.TypedValue(json_ietf_val=json.dumps(value).encode())))
    else:
        updates=[pb.Update(path=gnmi_path_generator('/'+path.lstrip('/')) if path else pb.Path(),
                           val=pb.TypedValue(json_ietf_val=json.dumps(content).encode()))]
    return pb.GetResponse(notification=[pb.Notification(update=updates)])


def register_vendor_handlers(server, receiver):
    for service, method, vendor in ENDPOINTS:
        def make_handler(brand):
            async def handle(requests, context):
                await receiver.identify(context, brand)
                async for request in requests:
                    if request.errors:
                        await context.abort(grpc.StatusCode.INVALID_ARGUMENT,'Device reported a telemetry error')
                    try:
                        response=decode_json(request.data)
                    except (ValueError,TypeError,UnicodeDecodeError):
                        await context.abort(grpc.StatusCode.UNIMPLEMENTED,'JSON telemetry required; binary GPB needs device schema adapter')
                    async def one():
                        yield response
                    await receiver.push(one(),context,vendor=brand,partial=True)
                    yield Envelope(req_id=request.req_id)
            return handle
        server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(service,{
            method:grpc.stream_stream_rpc_method_handler(make_handler(vendor),request_deserializer=Envelope.FromString,response_serializer=Envelope.SerializeToString)}),))
