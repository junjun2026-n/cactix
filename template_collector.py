# 文件名称：template_collector.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：根据声明式模板采集 SNMP 或 HTTP JSON 指标；注意：模板不执行脚本。
import asyncio
import http.client
import json
import math
from storage import TemplateBinding, CollectionTemplate, Device


def fetch_json(device,template,timeout):
    connection_type=http.client.HTTPSConnection if device.tls else http.client.HTTPConnection
    connection=connection_type(device.host,device.port,timeout=timeout)
    try:
        connection.request('GET',template['path'],headers={'Accept':'application/json'})
        response=connection.getresponse()
        if response.status!=200:raise RuntimeError(f'HTTP 状态 {response.status}')
        body=response.read(1024*1024+1)
        if len(body)>1024*1024:raise RuntimeError('JSON 响应超过 1 MB')
        return json.loads(body)
    finally:connection.close()


def bound_template(store,device_id):
    with store.session() as db:
        binding=db.get(TemplateBinding,device_id)
        row=db.get(CollectionTemplate,binding.template_id) if binding else None
        if row:return dict(json.loads(row.value),id=row.id)
        device=db.get(Device,device_id)
        if not device or device.kind!='snmp' or not device.brand.strip():return None
        candidates=[]
        for row in db.query(CollectionTemplate):
            data=json.loads(row.value)
            brands=[data.get('brand',''),*data.get('brand_aliases',[])]
            if data.get('auto_match') and data['protocol']=='snmp' and device.brand.strip().casefold() in [brand.strip().casefold() for brand in brands]:
                model=data.get('model','').strip().casefold()
                if not model or model==device.model.strip().casefold():candidates.append((bool(model),not bool(data.get('builtin_key')),row.id,data))
        if not candidates:return None
        _,_,identifier,data=max(candidates,key=lambda x:x[:3])
        return dict(data,id=identifier)


async def collect_template(store,device,template,timeout=3,partial=False):
    items=[m for m in template['metrics'] if m.get('enabled',True)]
    metrics,errors={},{}
    if template['protocol']=='snmp':
        from collector import SnmpClient
        client=SnmpClient(device.host,device.port,store.decrypt(device.secret))
        try:
            await client.open()
            for item in items:
                try:
                    if item.get('method','get')=='walk':
                        values=await asyncio.wait_for(client.walk_numeric(item['oid']),timeout+2)
                        values=[float(v) for v in values]
                        if not values:raise ValueError('OID 子树未返回数值')
                        method=item.get('aggregation','average')
                        value={'max':max,'min':min,'sum':sum,'average':lambda v:sum(v)/len(v)}[method](values)
                    else:
                        value=(await asyncio.wait_for(client.get(item['oid']),timeout+2))[0]
                    if value is None:raise ValueError('OID 不存在或未返回值')
                    if item.get('ratio_oid'):
                        free_values=await asyncio.wait_for(client.walk_numeric(item['ratio_oid']),timeout+2)
                        if not free_values:raise ValueError('空闲内存 OID 未返回数值')
                        free=sum(float(v) for v in free_values)
                        if value+free<=0:raise ValueError('内存总量必须大于零')
                        value=value/(value+free)*100
                    value=float(value)*item['scale']
                    if not math.isfinite(value):raise ValueError('返回非有限数字')
                    metrics[item['name']]=value
                except Exception as error:
                    errors[item['name']]=str(error)[:200] or '采集超时'
            if template.get('standard_sensors'):
                try:
                    sensor_values=await asyncio.wait_for(client.sensors(),timeout+3)
                    for name in ('current','power','fan_speed','voltage','sensor_temperature'):
                        if name in metrics:continue
                        if name in sensor_values:metrics[name]=sensor_values[name]
                        else:errors[name]='设备未提供有效的 ENTITY-SENSOR-MIB 数据'
                except Exception as error:
                    for name in ('current','power','fan_speed','voltage','sensor_temperature'):
                        if name not in metrics:errors[name]=str(error)[:200] or '传感器采集超时'
        except Exception as error:
            for item in items:
                if item['name'] not in metrics:errors[item['name']]=str(error)[:200] or '连接超时'
        finally:client.close()
        if partial:return {'metrics':metrics,'errors':errors}
        if errors:raise RuntimeError('; '.join(f'{k}: {v}' for k,v in errors.items()))
        return metrics
    else:
        payload=await asyncio.to_thread(fetch_json,device,template,timeout)
        values=[]
        for metric in items:
            value=payload
            for part in metric['path'].split('.'):
                value=value[int(part)] if isinstance(value,list) else value[part]
            values.append(value)
    for item,value in zip(items,values):
        if value is None:raise RuntimeError(f"采集项 {item['name']} 未返回值")
        value=float(value)*item['scale']
        if not math.isfinite(value):raise RuntimeError('采集项返回非有限数字')
        metrics[item['name']]=value
    return {'metrics':metrics,'errors':errors} if partial else metrics
