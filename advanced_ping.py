# 文件名称：advanced_ping.py | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：独立 ICMP 多包探测；注意：无 ICMP 权限或解析失败时记录未知，不以 TCP 代替 Ping。
from icmplib import async_ping


async def advanced_ping(host):
    result=await async_ping(host, count=3, interval=.2, timeout=1, privileged=False)
    return {
        'ping_availability':100 if result.is_alive else 0,
        'ping_loss':result.packet_loss*100,
        'ping_latency':result.avg_rtt if result.is_alive else None,
        'ping_min':result.min_rtt if result.is_alive else None,
        'ping_max':result.max_rtt if result.is_alive else None,
        'ping_jitter':result.jitter if result.is_alive else None,
    }
