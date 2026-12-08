# 文件名称：log_receiver.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：受控 UDP/TCP Syslog 接收及日志查询；注意：只向可信设备开放接收端口。
import asyncio
import ipaddress
import json
import re
import time
from contextlib import suppress
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from storage import Setting, DeviceLog, Alert, Device


class LogConfig(BaseModel):
    enabled: bool = False
    host: str = '0.0.0.0'
    port: int = Field(default=5514,ge=1,le=65535)
    protocol: str = Field(default='udp',pattern='^(udp|tcp)$')
    allowed_sources: list[str] = Field(default_factory=list,max_length=128)
    alert_severity: int = Field(default=3,ge=0,le=7)
    retention_days: int = Field(default=30,ge=1,le=365)

    @field_validator('host')
    @classmethod
    def valid_host(cls,value):
        ipaddress.ip_address(value);return value

    @field_validator('allowed_sources')
    @classmethod
    def valid_sources(cls,value):
        return [str(ipaddress.ip_network(x.strip(),strict=False)) for x in value]


class LogReceiver:
    def __init__(self,store):
        self.store=store;self.transport=None;self.server=None;self.worker=None
        self.queue=asyncio.Queue(maxsize=5000);self.config=LogConfig();self.error='';self.received=0;self.dropped=0
        self.connections=set();self.last_cleanup=0;self.last_seen={}

    def enqueue(self,data,source):
        address=ipaddress.ip_address(source)
        if self.config.allowed_sources and not any(address in ipaddress.ip_network(n) for n in self.config.allowed_sources):
            self.dropped+=1;return
        try:self.queue.put_nowait((time.time(),source,data[:65536].decode('utf-8',errors='replace')))
        except asyncio.QueueFull:self.dropped+=1

    async def tcp(self,reader,writer):
        self.connections.add(writer)
        try:
            while True:
                # RFC6587 octet-counted messages and newline-delimited messages.
                first=await asyncio.wait_for(reader.readexactly(1),120)
                prefix=first
                if first.isdigit():
                    while len(prefix)<12 and prefix[-1:].isdigit():
                        prefix+=await asyncio.wait_for(reader.readexactly(1),10)
                    if prefix[-1:]==b' ':
                        length=int(prefix[:-1])
                        if not 0<length<=65536:break
                        data=await asyncio.wait_for(reader.readexactly(length),15)
                    else:data=prefix+await asyncio.wait_for(reader.readline(),30)
                else:data=prefix+await asyncio.wait_for(reader.readline(),30)
                if len(data)>65536:break
                self.enqueue(data,writer.get_extra_info('peername')[0])
        except (asyncio.IncompleteReadError,asyncio.TimeoutError,ValueError,ConnectionError):pass
        finally:
            self.connections.discard(writer);writer.close()
            with suppress(Exception):await writer.wait_closed()

    def persist(self,batch):
        now=time.time()
        with self.store.session.begin() as db:
            hosts={d.host:d.id for d in db.query(Device)}
            for ts,source,message in batch:
                match=re.match(r'^<(\d{1,3})>',message)
                pri=int(match[1]) if match and int(match[1])<=191 else None
                severity=pri%8 if pri is not None else 6
                db.add(DeviceLog(received=ts,source=source,severity=severity,facility=pri//8 if pri is not None else None,message=message))
                if severity<=self.config.alert_severity:
                    key=(source,severity)
                    # One active alert per sender/severity, retain every original log.
                    if now-self.last_seen.get(key,0)>60:
                        device_id=hosts.get(source)
                        alert_key=f'syslog:{source}:{severity}'[:160]
                        if not db.query(Alert).filter_by(key=alert_key,recovered=None).first():
                            db.add(Alert(device_id=device_id,key=alert_key,title=f'Syslog {source} 等级{severity}: {message[:150]}',opened=ts))
                        if len(self.last_seen)>4096:self.last_seen.clear()
                        self.last_seen[key]=now
            if now-self.last_cleanup>3600:
                db.query(DeviceLog).filter(DeviceLog.received<now-self.config.retention_days*86400).delete()
                self.last_cleanup=now
        self.received+=len(batch)

    async def consume(self):
        while True:
            first=await self.queue.get();batch=[first]
            await asyncio.sleep(.1)
            while len(batch)<200 and not self.queue.empty():batch.append(self.queue.get_nowait())
            try:await asyncio.to_thread(self.persist,batch)
            except Exception:self.error='日志写入失败，请检查数据库';self.dropped+=len(batch)
            finally:
                for _ in batch:self.queue.task_done()

    async def start(self,config=None):
        self.config=config or LogConfig(**json.loads(self.store.settings().get('syslog','{}')))
        self.error=''
        if self.worker is None:self.worker=asyncio.create_task(self.consume())
        if not self.config.enabled:return
        try:
            if self.config.protocol=='udp':
                receiver=self
                class Datagram(asyncio.DatagramProtocol):
                    def datagram_received(self,data,addr):receiver.enqueue(data,addr[0])
                self.transport,_=await asyncio.get_running_loop().create_datagram_endpoint(Datagram,local_addr=(self.config.host,self.config.port))
            else:self.server=await asyncio.start_server(self.tcp,self.config.host,self.config.port,limit=65537)
        except OSError:
            self.error='日志端口监听失败，请检查端口占用、绑定地址或系统权限'
            raise

    async def stop(self,shutdown=False):
        if self.transport:self.transport.close();self.transport=None;await asyncio.sleep(0)
        if self.server:self.server.close();await self.server.wait_closed();self.server=None
        for writer in list(self.connections):writer.close()
        if shutdown and self.worker:
            with suppress(asyncio.TimeoutError):await asyncio.wait_for(self.queue.join(),5)
            self.worker.cancel()
            with suppress(asyncio.CancelledError):await self.worker
            self.worker=None


def log_router(store,authenticate,receiver):
    router=APIRouter(prefix='/api',dependencies=[Depends(authenticate)])

    @router.get('/syslog')
    def config():
        return dict(**json.loads(store.settings().get('syslog',LogConfig().model_dump_json())),listening=bool(receiver.server or receiver.transport),error=receiver.error,received=receiver.received,dropped=receiver.dropped)

    @router.put('/syslog')
    async def save(data:LogConfig):
        previous=receiver.config
        await receiver.stop()
        try:await receiver.start(data)
        except OSError:
            with suppress(OSError):await receiver.start(previous)
            raise HTTPException(400,'无法监听日志接收端口，原配置已恢复')
        with store.session.begin() as db:
            row=db.get(Setting,'syslog')
            if row:row.value=data.model_dump_json()
            else:db.add(Setting(key='syslog',value=data.model_dump_json()))
        return config()

    @router.get('/device-logs')
    def logs(page:int=Query(1,ge=1),page_size:int=Query(30,ge=1,le=200),q:str=Query('',max_length=200),severity:int=Query(7,ge=0,le=7)):
        with store.session() as db:
            query=db.query(DeviceLog).filter(DeviceLog.severity<=severity)
            if q:query=query.filter(DeviceLog.source.contains(q,autoescape=True)|DeviceLog.message.contains(q,autoescape=True))
            total=query.count();pages=max(1,(total+page_size-1)//page_size);page=min(page,pages)
            return dict(total=total,pages=pages,page=page,items=[{k:getattr(r,k) for k in ('id','received','source','severity','facility','message')} for r in query.order_by(DeviceLog.id.desc()).offset((page-1)*page_size).limit(page_size)])
    return router
