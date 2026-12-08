# 文件名称：topology.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：拓扑连线、布局及实时状态 API；注意：连线为人工确认的关系，不推测物理邻居。
import time
import json
from typing import Literal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func
from storage import Device, Interface, Sample, TopologyLink, TopologyPosition, TopologyNode, Setting


class AppearanceInput(BaseModel):
    display_name: str = Field(default='', max_length=120)
    graphic: Literal['auto','switch','router','server','firewall','application','cloud'] = 'auto'
    notes: str = Field(default='', max_length=2000)


class ManualNodeInput(BaseModel):
    name: str = Field(min_length=1, max_length=120, pattern=r'\S')
    host: str = Field(default='', max_length=255)
    graphic: Literal['site','switch','router','server','firewall','application','cloud'] = 'site'
    notes: str = Field(default='', max_length=2000)


class LinkInput(BaseModel):
    source: int
    target: int
    source_interface: int | None = Field(default=None, gt=0)
    target_interface: int | None = Field(default=None, gt=0)
    label: str = Field(default='', max_length=120)
    line_width: float = Field(default=3, ge=1, le=12, allow_inf_nan=False)
    bandwidth_bps: float | None = Field(default=None, gt=0, le=1e15, allow_inf_nan=False)

    @model_validator(mode='after')
    def distinct(self):
        if not self.source or not self.target or self.source == self.target:
            raise ValueError('请选择两台不同设备')
        return self


class PositionInput(BaseModel):
    device_id: int
    x: float = Field(ge=-100000, le=100000, allow_inf_nan=False)
    y: float = Field(ge=-100000, le=100000, allow_inf_nan=False)


class CurveInput(BaseModel):
    curve_x: float | None = Field(default=None, ge=-100000, le=100000, allow_inf_nan=False)
    curve_y: float | None = Field(default=None, ge=-100000, le=100000, allow_inf_nan=False)


def topology_router(store, authenticate):
    router = APIRouter(prefix='/api/topology', dependencies=[Depends(authenticate)])

    def node_exists(db, node_id):
        return db.get(Device, node_id) if node_id > 0 else db.get(TopologyNode, -node_id)

    @router.post('/manual-nodes')
    def add_manual_node(data: ManualNodeInput):
        with store.session.begin() as db:
            row = TopologyNode(**data.model_dump())
            db.add(row)
            db.flush()
            return {'id': -row.id}

    @router.put('/manual-nodes/{node_id}')
    def edit_manual_node(node_id: int, data: ManualNodeInput):
        with store.session.begin() as db:
            row = db.get(TopologyNode, -node_id) if node_id < 0 else None
            if not row:
                raise HTTPException(404, '图示节点不存在')
            for key, value in data.model_dump().items():
                setattr(row, key, value)
        return {'ok': True}

    @router.delete('/manual-nodes/{node_id}')
    def delete_manual_node(node_id: int):
        with store.session.begin() as db:
            row = db.get(TopologyNode, -node_id) if node_id < 0 else None
            if not row:
                raise HTTPException(404, '图示节点不存在')
            db.query(TopologyLink).filter((TopologyLink.source == node_id) | (TopologyLink.target == node_id)).delete(synchronize_session=False)
            db.query(TopologyPosition).filter_by(device_id=node_id).delete(synchronize_session=False)
            db.delete(row)
        return {'ok': True}

    @router.get('/nodes/{device_id}/appearance')
    def appearance(device_id: int):
        with store.session() as db:
            if not db.get(Device, device_id):
                raise HTTPException(404, '设备不存在')
            row = db.get(Setting, f'topology-node:{device_id}')
            return json.loads(row.value) if row else AppearanceInput().model_dump()

    @router.put('/nodes/{device_id}/appearance')
    def save_appearance(device_id: int, data: AppearanceInput):
        with store.session.begin() as db:
            if not db.get(Device, device_id):
                raise HTTPException(404, '设备不存在')
            row = db.get(Setting, f'topology-node:{device_id}')
            if row:
                row.value = data.model_dump_json()
            else:
                db.add(Setting(key=f'topology-node:{device_id}', value=data.model_dump_json()))
        return data

    @router.get('')
    def topology():
        cutoff = time.time() - int(store.settings()['interval']) * 3
        with store.session() as db:
            devices = db.query(Device).order_by(Device.id).all()
            interfaces = {r.id: r for r in db.query(Interface).all()}
            positions = {r.device_id: r for r in db.query(TopologyPosition).all()}
            latest = db.query(func.max(Sample.id).label('id')).filter(
                Sample.ts >= cutoff, Sample.metric.in_(['in_bps', 'out_bps'])).group_by(
                    Sample.device_id, Sample.interface_id, Sample.metric).subquery()
            rates = {(s.interface_id, s.metric): s.value for s in db.query(Sample).join(latest, Sample.id == latest.c.id)}
            nodes = []
            appearances = {r.key: json.loads(r.value) for r in db.query(Setting).filter(Setting.key.like('topology-node:%'))}
            for i, d in enumerate(devices):
                pos = positions.get(d.id)
                nodes.append(dict(id=d.id, name=d.name, host=d.host, kind=d.kind, status=d.status,
                                  **appearances.get(f'topology-node:{d.id}', AppearanceInput().model_dump()),
                                  enabled=d.enabled, stale=not d.last_poll or d.last_poll < cutoff,
                                  x=pos.x if pos else (i % 5)*240, y=pos.y if pos else (i // 5)*180))
            for manual in db.query(TopologyNode).order_by(TopologyNode.id):
                pos = positions.get(-manual.id)
                index = len(nodes)
                nodes.append(dict(id=-manual.id, name=manual.name, display_name=manual.name,
                                  host=manual.host or '—', kind='manual', graphic=manual.graphic,
                                  notes=manual.notes, status='unknown', enabled=False, stale=False,
                                  x=pos.x if pos else (index % 5)*240,
                                  y=pos.y if pos else (index // 5)*180))
            links = []
            for link in db.query(TopologyLink).order_by(TopologyLink.id):
                item = {k: getattr(link, k) for k in ('id', 'source', 'target', 'source_interface', 'target_interface', 'label', 'line_width', 'bandwidth_bps', 'curve_x', 'curve_y')}
                # Use one endpoint only; two endpoints measure the same traffic.
                endpoint = interfaces.get(link.source_interface) or interfaces.get(link.target_interface)
                capacity = link.bandwidth_bps or (endpoint.speed if endpoint and endpoint.speed else None)
                item.update(in_bps=None, out_bps=None, forward_bps=None, reverse_bps=None,
                            effective_bandwidth_bps=capacity, utilization=None, status='unknown')
                if endpoint:
                    item['measured_device_id'] = endpoint.device_id
                    item['forward_bps'] = rates.get((endpoint.id,'out_bps' if endpoint.device_id == link.source else 'in_bps')) if endpoint.enabled else None
                    item['reverse_bps'] = rates.get((endpoint.id,'in_bps' if endpoint.device_id == link.source else 'out_bps')) if endpoint.enabled else None
                    item['interface_name'] = endpoint.name
                    item['status'] = endpoint.status if endpoint.enabled and endpoint.counter_time and endpoint.counter_time >= cutoff else 'unknown'
                    if endpoint.enabled:
                        for metric in ('in_bps', 'out_bps'):
                            item[metric] = rates.get((endpoint.id, metric))
                    values = [item[k] for k in ('in_bps', 'out_bps') if item[k] is not None]
                    if values and capacity and capacity > 0:
                        item['utilization'] = max(values) / capacity * 100
                links.append(item)
            return {'nodes': nodes, 'links': links}

    def validate(db, data, exclude=None):
        for device_id, interface_id in ((data.source, data.source_interface), (data.target, data.target_interface)):
            if not node_exists(db, device_id):
                raise HTTPException(404, '设备不存在')
            if interface_id:
                interface = db.get(Interface, interface_id)
                if not interface or interface.device_id != device_id:
                    raise HTTPException(400, '接口不属于所选设备')
                if not interface.enabled:
                    raise HTTPException(400, '请选择已启用采集并生成图形的接口')
        query = db.query(TopologyLink)
        if exclude:
            query = query.filter(TopologyLink.id != exclude)
        for existing in query:
            forward = (existing.source, existing.target, existing.source_interface, existing.target_interface)
            reverse = (existing.target, existing.source, existing.target_interface, existing.source_interface)
            key = (data.source, data.target, data.source_interface, data.target_interface)
            if key in (forward, reverse):
                raise HTTPException(409, '该连接已存在')

    @router.post('/links')
    def add_link(data: LinkInput):
        with store.session.begin() as db:
            validate(db, data)
            row = TopologyLink(**data.model_dump()); db.add(row); db.flush()
            return {'id': row.id}

    @router.put('/links/{link_id}')
    def edit_link(link_id: int, data: LinkInput):
        with store.session.begin() as db:
            row = db.get(TopologyLink, link_id)
            if not row:
                raise HTTPException(404, '连接不存在')
            validate(db, data, link_id)
            for key, value in data.model_dump().items():
                setattr(row, key, value)
        return {'ok': True}

    @router.put('/links/{link_id}/curve')
    def edit_curve(link_id: int, data: CurveInput):
        with store.session.begin() as db:
            row = db.get(TopologyLink, link_id)
            if not row:
                raise HTTPException(404, '连接不存在')
            row.curve_x, row.curve_y = data.curve_x, data.curve_y
        return {'ok': True}

    @router.delete('/links/{link_id}')
    def delete_link(link_id: int):
        with store.session.begin() as db:
            row = db.get(TopologyLink, link_id)
            if not row:
                raise HTTPException(404, '连接不存在')
            db.delete(row)
        return {'ok': True}

    @router.put('/positions')
    def positions(data: Annotated[list[PositionInput], Field(max_length=128)]):
        if len({p.device_id for p in data}) != len(data):
            raise HTTPException(400, '设备坐标重复')
        with store.session.begin() as db:
            for p in data:
                if not node_exists(db, p.device_id):
                    raise HTTPException(404, '设备不存在')
                row = db.get(TopologyPosition, p.device_id)
                if row:
                    row.x, row.y = p.x, p.y
                else:
                    db.add(TopologyPosition(**p.model_dump()))
        return {'ok': True}

    return router
