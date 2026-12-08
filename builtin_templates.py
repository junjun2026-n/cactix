# 文件名称：builtin_templates.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：主流网络设备预置 SNMP 模板；注意：具体指标依赖设备型号、MIB 和访问权限。
import json
from storage import CollectionTemplate


PING_METRICS = [
    {'name':'ping_availability','label':'Advanced Ping 存活率','unit':'%'},
    {'name':'ping_loss','label':'Advanced Ping 丢包率','unit':'%'},
    {'name':'ping_latency','label':'Advanced Ping 平均延迟','unit':'ms'},
    {'name':'ping_min','label':'Advanced Ping 最小延迟','unit':'ms'},
    {'name':'ping_max','label':'Advanced Ping 最大延迟','unit':'ms'},
    {'name':'ping_jitter','label':'Advanced Ping 抖动','unit':'ms'},
]


def metric(name, label, oid, unit='%', method='walk', **extra):
    return dict(name=name, label=label, oid=oid, unit=unit, method=method,
                aggregation='average', scale=1, enabled=True, **extra)


def builtin_templates():
    profiles = [
        ('huawei','华为 Huawei','Huawei',['华为'],[
            metric('cpu','CPU 使用率','1.3.6.1.4.1.2011.5.25.31.1.1.1.1.5'),
            metric('memory','内存使用率','1.3.6.1.4.1.2011.5.25.31.1.1.1.1.7'),
            metric('temperature','实体温度','1.3.6.1.4.1.2011.5.25.31.1.1.1.1.11','℃')]),
        ('h3c','新华三 H3C','H3C',['新华三','HPE Comware','HP Comware'],[
            metric('cpu','CPU 使用率','1.3.6.1.4.1.25506.2.6.1.1.1.1.6'),
            metric('memory','内存使用率','1.3.6.1.4.1.25506.2.6.1.1.1.1.8'),
            metric('temperature','实体温度','1.3.6.1.4.1.25506.2.6.1.1.1.1.12','℃')]),
        ('cisco','思科 Cisco IOS','Cisco',['思科','Cisco IOS','Cisco IOS XE'],[
            metric('cpu','CPU 五秒使用率','1.3.6.1.4.1.9.9.109.1.1.1.1.8'),
            metric('memory','内存池使用率','1.3.6.1.4.1.9.9.48.1.1.1.5',aggregation_override='sum',
                   ratio_oid='1.3.6.1.4.1.9.9.48.1.1.1.6',ratio_mode='used_free')]),
        ('juniper','瞻博 Juniper Junos','Juniper',['瞻博','Junos'],[
            metric('cpu','CPU 使用率','1.3.6.1.4.1.2636.3.1.13.1.8'),
            metric('memory','缓冲内存使用率','1.3.6.1.4.1.2636.3.1.13.1.11'),
            metric('temperature','实体温度','1.3.6.1.4.1.2636.3.1.13.1.7','℃')]),
        ('fortinet','飞塔 FortiGate','Fortinet',['飞塔','FortiGate'],[
            metric('cpu','CPU 使用率','1.3.6.1.4.1.12356.101.4.1.3.0',method='get'),
            metric('memory','内存使用率','1.3.6.1.4.1.12356.101.4.1.4.0',method='get')]),
    ]
    for key, label, brand, aliases in [
        ('ruijie','锐捷 Ruijie（标准 MIB）','Ruijie',['锐捷']),
        ('arista','Arista（标准 MIB）','Arista',[]),
        ('zte','中兴 ZTE（标准 MIB）','ZTE',['中兴']),
        ('generic','通用网络设备（标准 MIB）','Generic',['通用']),
    ]:
        profiles.append((key,label,brand,aliases,[metric('cpu','HOST-RESOURCES CPU 使用率','1.3.6.1.2.1.25.3.3.1.2')]))
    result=[]
    for key,label,brand,aliases,items in profiles:
        for item in items:
            if 'aggregation_override' in item:item['aggregation']=item.pop('aggregation_override')
        result.append(dict(builtin_key=key, name=label, brand=brand, brand_aliases=aliases,
                           model='', auto_match=True, category='device', protocol='snmp', path='/',
                           standard_sensors=True, metrics=[metric('uptime','系统运行时间','1.3.6.1.2.1.1.3.0','秒',method='get',scale_override=.01),*items]))
        uptime=result[-1]['metrics'][0]
        uptime['scale']=uptime.pop('scale_override')
    return result


def install_builtin_templates(store):
    with store.session.begin() as db:
        existing={json.loads(row.value).get('builtin_key') for row in db.query(CollectionTemplate)}
        for template in builtin_templates():
            if template['builtin_key'] not in existing:
                db.add(CollectionTemplate(name=template['name'],value=json.dumps(template,ensure_ascii=False)))
