# 文件名称：extensions.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：采集模板、95计费及数据库配置；注意：数据库切换在重启后生效，不自动迁移历史数据。
import json
import math
import os
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL, make_url
from storage import Base, Device, Interface, Sample, Setting, CollectionTemplate, TemplateBinding


class MetricInput(BaseModel):
    name: str = Field(pattern=r'^[a-zA-Z][a-zA-Z0-9_]{0,39}$')
    label: str = Field(default='', max_length=100)
    enabled: bool = True
    method: Literal['get','walk'] = 'get'
    aggregation: Literal['average','max','min','sum'] = 'average'
    oid: str = Field(default='', max_length=200)
    path: str = Field(default='', max_length=512)
    scale: float = Field(default=1, allow_inf_nan=False)
    threshold: float | None = Field(default=None, allow_inf_nan=False)
    lower_threshold: float | None = Field(default=None, allow_inf_nan=False)
    unit: str = Field(default='', max_length=20)
    ratio_oid: str = Field(default='', max_length=200)
    ratio_mode: Literal['used_free'] = 'used_free'


class TemplateInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    category: Literal['device', 'application'] = 'device'
    protocol: Literal['snmp', 'http_json']
    brand: str = Field(default='', max_length=80)
    model: str = Field(default='', max_length=120)
    auto_match: bool = False
    standard_sensors: bool = False
    path: str = Field(default='/', max_length=512)
    metrics: list[MetricInput] = Field(min_length=1, max_length=64)

    @model_validator(mode='after')
    def valid(self):
        names = [m.name for m in self.metrics]
        if len(set(names)) != len(names) or any(n in ('in_bps','out_bps','availability','latency') or n.startswith('ping_') for n in names):
            raise ValueError('采集项名称重复或与系统指标冲突，请使用自定义指标名')
        if not self.path.startswith('/') or self.path.startswith('//') or '#' in self.path:
            raise ValueError('HTTP 路径需为 / 开头的相对路径')
        if self.protocol == 'snmp' and any(not re.fullmatch(r'\d+(?:\.\d+)+',m.oid) for m in self.metrics):
            raise ValueError('SNMP 采集项必须填写数字 OID')
        if any(m.ratio_oid and not re.fullmatch(r'\d+(?:\.\d+)+',m.ratio_oid) for m in self.metrics):
            raise ValueError('比率计算 OID 无效')
        if self.protocol == 'http_json' and any(not m.path for m in self.metrics):
            raise ValueError('HTTP 采集项必须填写 JSON 字段路径')
        if self.auto_match and (self.protocol != 'snmp' or not self.brand.strip()):
            raise ValueError('自动匹配必须为 SNMP 模板并填写品牌')
        if not any(m.enabled for m in self.metrics):
            raise ValueError('至少启用一个采集项')
        return self


class BindingInput(BaseModel):
    template_id: int | None = None


class TemplateProbe(BaseModel):
    device_id: int = Field(gt=0)
    template: TemplateInput


class BillingGraphInput(BaseModel):
    interface_id: int = Field(gt=0)
    direction: Literal['in', 'out', 'max'] = 'max'
    bucket_minutes: int = Field(default=5, ge=1, le=60)


class BillingInput(BillingGraphInput):
    price_per_mbps: float = Field(default=0, ge=0, allow_inf_nan=False)


class DatabaseInput(BaseModel):
    type: Literal['sqlite','postgresql','mysql']
    host: str = Field(default='', max_length=253)
    port: int = Field(default=5432, ge=1, le=65535)
    database: str = Field(default='', max_length=200)
    username: str = Field(default='', max_length=200)
    password: str = Field(default='', max_length=4096)
    file: str = Field(default='cactix.db', max_length=200)


def percentile95(values):
    values = sorted(values)
    return values[max(0, len(values)-math.floor(len(values)*.05)-1)] if values else None


def extension_router(store, authenticate):
    router=APIRouter(prefix='/api', dependencies=[Depends(authenticate)])

    @router.get('/templates')
    def templates():
        with store.session() as db:
            return [dict(id=r.id,**json.loads(r.value)) for r in db.query(CollectionTemplate).order_by(CollectionTemplate.id)]

    @router.post('/templates')
    def import_template(data: TemplateInput):
        with store.session.begin() as db:
            row=CollectionTemplate(name=data.name,value=data.model_dump_json());db.add(row);db.flush()
            return {'id':row.id}

    @router.put('/templates/{template_id}')
    def update_template(template_id:int,data:TemplateInput):
        with store.session.begin() as db:
            row=db.get(CollectionTemplate,template_id)
            if not row:raise HTTPException(404,'模板不存在')
            previous=json.loads(row.value)
            value=data.model_dump()
            for key in ('builtin_key','brand_aliases'):
                if key in previous:value[key]=previous[key]
            row.name,row.value=data.name,json.dumps(value,ensure_ascii=False)
        return {'ok':True}

    @router.post('/template-probe')
    async def probe_template(data:TemplateProbe):
        from template_collector import collect_template
        with store.session() as db:
            device=db.get(Device,data.device_id)
            if not device:raise HTTPException(404,'设备不存在')
            if data.template.protocol=='snmp' and device.kind!='snmp':raise HTTPException(400,'请选择 SNMP 设备')
        values=await collect_template(store,device,data.template.model_dump(),partial=True)
        return values

    @router.delete('/templates/{template_id}')
    def remove_template(template_id:int):
        with store.session.begin() as db:
            if db.query(TemplateBinding).filter_by(template_id=template_id).first():
                raise HTTPException(409,'模板已绑定设备，请先解除绑定')
            row=db.get(CollectionTemplate,template_id)
            if not row: raise HTTPException(404,'模板不存在')
            if json.loads(row.value).get('builtin_key'):raise HTTPException(409,'系统预置模板不能删除，可编辑采集项或选择其他模板')
            db.delete(row)
        return {'ok':True}

    @router.get('/devices/{device_id}/template')
    def binding(device_id:int):
        from template_collector import bound_template
        result=bound_template(store,device_id)
        with store.session() as db:
            row=db.get(TemplateBinding,device_id)
            return {'template_id':row.template_id if row else None,'effective_template_id':result.get('id') if result else None,'automatic':bool(result and not row)}

    @router.put('/devices/{device_id}/template')
    def bind(device_id:int,data:BindingInput):
        with store.session.begin() as db:
            device=db.get(Device,device_id)
            if not device: raise HTTPException(404,'设备不存在')
            row=db.get(TemplateBinding,device_id)
            if data.template_id is None:
                if row: db.delete(row)
            else:
                template=db.get(CollectionTemplate,data.template_id)
                if not template: raise HTTPException(404,'模板不存在')
                if json.loads(template.value)['protocol']=='snmp' and device.kind!='snmp':
                    raise HTTPException(400,'SNMP 模板需绑定 SNMP 设备')
                if not device.host: raise HTTPException(400,'设备需配置采集地址')
                if row: row.template_id=data.template_id
                else: db.add(TemplateBinding(device_id=device_id,template_id=data.template_id))
        return {'ok':True}

    @router.get('/template-samples')
    def template_samples(device_id:int):
        from template_collector import bound_template
        config=bound_template(store,device_id)
        with store.session() as db:
            device=db.get(Device,device_id)
            if not device:raise HTTPException(404,'设备不存在')
            status=db.get(Setting,f'template-status:{device_id}')
            errors=json.loads(status.value).get('errors',{}) if status else {}
            result=[]
            from builtin_templates import PING_METRICS
            ping_status=db.get(Setting,f'ping-status:{device_id}')
            ping_error=json.loads(ping_status.value).get('error','') if ping_status else ''
            metrics=list(config['metrics']) if config else []
            if config and config.get('standard_sensors'):
                names={m['name'] for m in metrics}
                metrics.extend(dict(name=name,label=label,unit=unit) for name,label,unit in [
                    ('current','电流','A'),('power','功率','W'),('fan_speed','风扇转速','RPM'),('voltage','电压','V'),('sensor_temperature','传感器温度','℃')
                ] if name not in names)
            for metric in [*metrics,*PING_METRICS]:
                sample=db.query(Sample).filter_by(device_id=device_id,interface_id=None,metric=metric['name']).order_by(Sample.ts.desc()).first()
                error=ping_error if metric['name'].startswith('ping_') else (device.error if device.status=='down' else errors.get(metric['name'],''))
                result.append(dict(**metric,value=sample.value if sample else None,ts=sample.ts if sample else None,error=error))
            return result

    @router.get('/billing')
    def billing_config():
        return json.loads(store.settings().get('billing','null'))

    @router.put('/billing')
    def save_billing(data:BillingInput):
        with store.session.begin() as db:
            interface=db.get(Interface,data.interface_id)
            if not interface:raise HTTPException(404,'接口不存在')
            if not interface.enabled:raise HTTPException(400,'请选择已启用采集并生成图形的计费接口')
            row=db.get(Setting,'billing')
            if row:row.value=data.model_dump_json()
            else:db.add(Setting(key='billing',value=data.model_dump_json()))
        return data

    @router.get('/billing/graphs')
    def billing_graphs():
        with store.session() as db:
            result=[]
            for port in db.query(Interface).filter_by(enabled=True):
                row=db.get(Setting,f'graph:{port.id}')
                config=json.loads(row.value).get('billing') if row else None
                device=db.get(Device,port.device_id)
                if config and device:
                    result.append(dict(id=port.id,device_id=device.id,device_name=device.name,host=device.host,interface=port.name,title=f'{device.name} - {port.name} - 95带宽',billing=config))
            return result

    @router.put('/billing/graphs')
    def save_billing_graph(data:BillingGraphInput):
        with store.session.begin() as db:
            port=db.get(Interface,data.interface_id)
            if not port or not port.enabled:raise HTTPException(400,'请选择已启用采集并生成图形的接口')
            key=f'graph:{port.id}'
            row=db.get(Setting,key)
            options=json.loads(row.value) if row else {}
            options['billing']=data.model_dump()
            if row:row.value=json.dumps(options)
            else:db.add(Setting(key=key,value=json.dumps(options)))
        return data

    @router.delete('/billing/graphs/{interface_id}')
    def delete_billing_graph(interface_id:int):
        with store.session.begin() as db:
            row=db.get(Setting,f'graph:{interface_id}')
            if row:
                options=json.loads(row.value)
                options.pop('billing',None)
                row.value=json.dumps(options)
        return {'ok':True}

    @router.get('/billing/report')
    def billing_report(start:float,end:float,interface_id:int|None=None):
        if not math.isfinite(start) or not math.isfinite(end) or end<=start or end-start>366*86400:
            raise HTTPException(400,'统计范围需为 1 年以内的有效时间段')
        if interface_id is None:
            config=billing_config()
        else:
            with store.session() as db:
                row=db.get(Setting,f'graph:{interface_id}')
                port=db.get(Interface,interface_id)
                config=json.loads(row.value).get('billing') if row and port and port.enabled else None
        if not config:raise HTTPException(400,'请先配置计费接口')
        step=config['bucket_minutes']*60
        with store.session() as db:
            samples=db.query(Sample).filter(Sample.interface_id==config['interface_id'],Sample.metric.in_(['in_bps','out_bps']),Sample.ts>=start,Sample.ts<end).all()
        buckets={}
        for s in samples:
            if s.value is None or not math.isfinite(s.value) or s.value<0:continue
            k=int((s.ts-start)//step)
            buckets.setdefault(k,{}).setdefault(s.metric,[]).append(s.value)
        values=[]
        points=[]
        for index,row in sorted(buckets.items()):
            means={k:sum(v)/len(v) for k,v in row.items()}
            if config['direction']=='max':
                value=max(means.values()) if len(means)==2 else None
            else:value=means.get(config['direction']+'_bps')
            points.append((index,value))
            if value is not None:values.append(value)
        p95=percentile95(values)
        expected=math.ceil((end-start)/step)
        timeline={index:value for index,value in points}
        chart=[[],[],[]]
        for index in range(expected):
            chart[0].append(start+index*step)
            chart[1].append(timeline.get(index))
            chart[2].append(p95)
        return dict(config=config,start=start,end=end,p95_bps=p95,estimated_amount=None if p95 is None or interface_id is not None else p95/1e6*config['price_per_mbps'],data=chart,valid_buckets=len(values),expected_buckets=expected,coverage=100*len(values)/expected,discarded=math.floor(len(values)*.05),complete=len(values)==expected)

    def database_url(data):
        if data.type=='sqlite':
            if not re.fullmatch(r'[\w.-]+\.db',data.file) or '..' in data.file:raise HTTPException(400,'SQLite 文件须为数据目录下的 .db 文件名')
            return URL.create('sqlite',database=str(store.data_dir/data.file))
        if not data.host.strip() or not data.database.strip() or not data.username.strip():
            raise HTTPException(400,'请填写主机、数据库名和用户名')
        password=data.password
        path=store.data_dir/'database.enc'
        if not password:
            saved=make_url(json.loads(store.cipher.decrypt(path.read_bytes()))['url']) if path.exists() else make_url(store.url)
            if saved.get_backend_name()==data.type and saved.host==data.host and saved.username==data.username:
                password=saved.password
        return URL.create('postgresql+psycopg' if data.type=='postgresql' else 'mysql+pymysql',username=data.username,password=password,host=data.host,port=data.port,database=data.database,query={'charset':'utf8mb4'} if data.type=='mysql' else {})

    @router.get('/database')
    def database():
        url=make_url(store.url)
        path=store.data_dir/'database.enc'
        pending=make_url(json.loads(store.cipher.decrypt(path.read_bytes()))['url']) if path.exists() else url
        return dict(type=pending.get_backend_name(),host=pending.host or '',port=pending.port or (3306 if pending.get_backend_name()=='mysql' else 5432),database=pending.database if pending.get_backend_name()!='sqlite' else '',username=pending.username or '',password='',has_password=bool(pending.password),file=os.path.basename(pending.database or 'cactix.db'),active_type=url.get_backend_name(),restart_required=pending!=url,environment_override=bool(os.getenv('CACTIX_DATABASE_URL')))

    def connect_database(data,initialize=False):
        url=database_url(data)
        engine=None
        try:
            engine=create_engine(url,pool_pre_ping=True,connect_args={'connect_timeout':5} if data.type!='sqlite' else {})
            with engine.connect() as connection:connection.execute(text('SELECT 1'))
            if initialize:Base.metadata.create_all(engine)
        except Exception:
            raise HTTPException(400,'连接或初始化失败，请检查地址、驱动、账号权限及数据库是否已创建')
        finally:
            if engine is not None:engine.dispose()
        return url

    @router.post('/database/test')
    def test_database(data:DatabaseInput):
        connect_database(data);return {'ok':True}

    @router.post('/database/initialize')
    def initialize(data:DatabaseInput):
        connect_database(data,True);return {'ok':True}

    @router.put('/database')
    def save_database(data:DatabaseInput):
        url=connect_database(data)
        path=store.data_dir/'database.enc';temporary=path.with_suffix('.tmp')
        temporary.write_bytes(store.cipher.encrypt(json.dumps({'url':url.render_as_string(hide_password=False)}).encode()))
        temporary.replace(path)
        return {'ok':True,'restart_required':True}

    return router
