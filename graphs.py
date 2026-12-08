# 文件名称：graphs.py | 生成日期：2026-11-27 | 修改日期：2026-11-27
# 版本信息：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：图形目录与显示设置；注意：隐藏图形不删除采样。
import json
import uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from storage import Device, Interface, Sample, Setting


class GraphOptions(BaseModel):
    title: str = Field(default='', max_length=160)
    favorite: bool = False


class GroupInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class Assignment(BaseModel):
    interface_ids: list[int | str] = Field(min_length=1, max_length=2000)
    group_id: str = ''


class MetricSelection(BaseModel):
    metrics: list[str] = Field(max_length=80)


def device_metrics(store, device):
    from template_collector import bound_template
    from builtin_templates import PING_METRICS
    template=bound_template(store,device.id)
    metrics=list(template['metrics']) if template else []
    if device.kind=='local':metrics.extend([dict(name='cpu',label='CPU 使用率',unit='%'),dict(name='memory',label='内存使用率',unit='%')])
    if template and template.get('standard_sensors'):
        metrics.extend(dict(name=name,label=label,unit=unit) for name,label,unit in [
            ('current','电流','A'),('power','功率','W'),('fan_speed','风扇转速','RPM'),('voltage','电压','V'),('sensor_temperature','传感器温度','℃')])
    metrics.extend([dict(name='latency',label='协议响应延迟',unit='ms'),*PING_METRICS])
    return list({metric['name']:metric for metric in metrics}.values())


def graph_router(store, authenticate):
    router = APIRouter(prefix='/api/graphs', dependencies=[Depends(authenticate)])

    @router.get('/metrics/{device_id}')
    def metric_choices(device_id: int):
        with store.session() as db:
            device=db.get(Device,device_id)
            if not device:raise HTTPException(404,'设备不存在')
            options=[]
            for metric in device_metrics(store,device):
                key=f"metric:{device_id}:{metric['name']}"
                row=db.get(Setting,f'graph:{key}')
                latest=db.query(Sample).filter_by(device_id=device_id,interface_id=None,metric=metric['name']).order_by(Sample.ts.desc()).first()
                options.append(dict(name=metric['name'],label=metric.get('label') or metric['name'],unit=metric.get('unit',''),
                                    selected=bool(row and json.loads(row.value).get('visible')),
                                    enabled=metric.get('enabled',True),value=latest.value if latest else None,
                                    ts=latest.ts if latest else None))
            return options

    @router.put('/metrics/{device_id}')
    def select_metrics(device_id: int, data: MetricSelection):
        with store.session.begin() as db:
            device=db.get(Device,device_id)
            if not device:raise HTTPException(404,'设备不存在')
            allowed={m['name'] for m in device_metrics(store,device)}
            if set(data.metrics)-allowed:raise HTTPException(400,'包含不属于设备的指标')
            for name in allowed:
                key=f'graph:metric:{device_id}:{name}'
                row=db.get(Setting,key)
                value=json.loads(row.value) if row else {}
                value['visible']=name in data.metrics
                if row:row.value=json.dumps(value)
                elif value['visible']:db.add(Setting(key=key,value=json.dumps(value)))
        return {'ok':True}

    @router.get('/groups')
    def groups():
        with store.session() as db:
            return [{'id': s.key.removeprefix('graph-group:'), 'name': s.value}
                    for s in db.query(Setting).filter(Setting.key.like('graph-group:%')).order_by(Setting.value)]

    @router.post('/groups')
    def create_group(data: GroupInput):
        name = data.name.strip()
        if not name:
            raise HTTPException(422, '分组名称不能为空')
        group_id = uuid.uuid4().hex
        with store.session.begin() as db:
            db.add(Setting(key=f'graph-group:{group_id}', value=name))
        return {'id': group_id, 'name': name}

    @router.put('/groups/{group_id}')
    def rename_group(group_id: str, data: GroupInput):
        if not data.name.strip():
            raise HTTPException(422, '分组名称不能为空')
        with store.session.begin() as db:
            row = db.get(Setting, f'graph-group:{group_id}')
            if not row:
                raise HTTPException(404, '分组不存在')
            row.value = data.name.strip()
        return {'ok': True}

    @router.delete('/groups/{group_id}')
    def delete_group(group_id: str):
        with store.session.begin() as db:
            row = db.get(Setting, f'graph-group:{group_id}')
            if not row:
                raise HTTPException(404, '分组不存在')
            for pref in db.query(Setting).filter(Setting.key.like('graph:%')):
                value = json.loads(pref.value)
                if value.get('group_id') == group_id:
                    value.pop('group_id')
                    pref.value = json.dumps(value)
            db.delete(row)
        return {'ok': True}

    @router.put('/assignment')
    def assign(data: Assignment):
        ids = set(data.interface_ids)
        with store.session.begin() as db:
            if data.group_id and not db.get(Setting, f'graph-group:{data.group_id}'):
                raise HTTPException(404, '分组不存在')
            port_ids={identifier for identifier in ids if isinstance(identifier,int) or str(identifier).isdigit()}
            found = {str(r.id) for r in db.query(Interface).filter(Interface.id.in_([int(identifier) for identifier in port_ids]))}
            for identifier in ids-port_ids:
                row=db.get(Setting,f'graph:{identifier}')
                if row and json.loads(row.value).get('visible'):found.add(str(identifier))
            if found != {str(identifier) for identifier in ids}:
                raise HTTPException(404, '部分接口不存在，未修改任何图形')
            for interface_id in ids:
                key = f'graph:{interface_id}'
                row = db.get(Setting, key)
                value = json.loads(row.value) if row else {}
                value['group_id'] = data.group_id
                if row:
                    row.value = json.dumps(value)
                else:
                    db.add(Setting(key=key, value=json.dumps(value)))
        return {'ok': True, 'updated': len(ids)}

    @router.get('')
    def catalog():
        with store.session() as db:
            devices = {d.id: d for d in db.query(Device)}
            options = {s.key.removeprefix('graph:'): json.loads(s.value) for s in db.query(Setting).filter(Setting.key.like('graph:%'))}
            result = []
            for row in db.query(Interface).order_by(Interface.device_id, Interface.id):
                if row.device_id not in devices or not row.enabled:
                    continue
                d = devices[row.device_id]
                key = str(row.id)
                pref = options.get(key, {})
                result.append({'id': row.id, 'device_id': d.id, 'device_name': d.name, 'host': d.host,
                               'interface': row.name, 'enabled': row.enabled, 'device_enabled': d.enabled,
                               'title': pref.get('title') or f'{d.name} - {row.name} - 流量',
                               'billing': pref.get('billing'),
                               'custom_title': pref.get('title', ''), 'favorite': pref.get('favorite', False),
                               'group_id': pref.get('group_id', '')})
            for key,pref in options.items():
                if not key.startswith('metric:') or not pref.get('visible'):continue
                _,device_id,name=key.split(':',2)
                device=devices.get(int(device_id))
                if not device:continue
                metric=next((m for m in device_metrics(store,device) if m['name']==name),None)
                if not metric:metric=dict(name=name,label=name,unit='',enabled=False)
                label=metric.get('label') or name
                result.append(dict(id=key,device_id=device.id,device_name=device.name,host=device.host,
                                   interface=label,metric=name,unit=metric.get('unit',''),enabled=metric.get('enabled',True),device_enabled=device.enabled,
                                   title=pref.get('title') or f'{device.name} - {label}',custom_title=pref.get('title',''),
                                   favorite=pref.get('favorite',False),group_id=pref.get('group_id','')))
            return result

    @router.put('/{interface_id}')
    def options(interface_id: str, data: GraphOptions):
        with store.session.begin() as db:
            if interface_id.startswith('metric:'):
                row=db.get(Setting,f'graph:{interface_id}')
                if not row or not json.loads(row.value).get('visible'):raise HTTPException(404,'图形不存在')
            elif not interface_id.isdigit() or not db.get(Interface, int(interface_id)):
                raise HTTPException(404, '接口不存在')
            key = f'graph:{interface_id}'
            row = db.get(Setting, key)
            pref = json.loads(row.value) if row else {}
            pref.update(title=data.title.strip(), favorite=data.favorite)
            value = json.dumps(pref)
            if row:
                row.value = value
            else:
                db.add(Setting(key=key, value=value))
        return {'ok': True}

    return router
