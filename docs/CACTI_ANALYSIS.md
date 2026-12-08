# Cacti 分析与 Cactix 重写方案

分析日期：2026-11-27。作者：JUN。请遵守版权协议。

## 源码参考

- [Cacti README](https://github.com/Cacti/cacti/blob/develop/README.md)：PHP、SNMP、RRDtool、多采集器、权限与插件体系。
- [Cacti poller.php](https://github.com/Cacti/cacti/blob/develop/poller.php)：采集器状态、调度、缓存及进程协作。
- [Cacti lib/rrd.php](https://github.com/Cacti/cacti/blob/develop/lib/rrd.php)：RRDtool 文件、命令调用及代理处理。
- [uPlot](https://github.com/leeoniya/uPlot)：本地 Canvas 时间序列图，适合流量曲线、缩放和游标查询。

本次通过 GitHub Contents API 读取的文件 SHA：README `3474fc74bb39efd6ab9e3976ba9d4132ce759bd7`，poller `cfafe5dcc0048b1daef0055e3ee2a388bb4b1c9e`，rrd `9a8a2844fc92a6edcc3e1dbb5029eda1a08c838c`，uPlot README `11704bb780444d20b4734e323ee1adf357093838`。文件 SHA 用于标识当时读取的内容，不代表后续上游版本。

## 保留与简化

| 方面 | Cacti | Cactix 首版 |
| --- | --- | --- |
| 技术 | PHP + RRDtool + 数据库 | Python FastAPI + SQLAlchemy + uPlot |
| 配置 | 设备、数据模板、图模板、数据源、RRA | 设备地址、团体字，发现接口后直接采集 |
| 采集 | SNMP、脚本、插件、分布式采集器 | 本机 CPU/内存/网卡、SNMP v2c、TCP、gRPC 健康检查、gNMI 配置与状态周期采集 |
| 存储 | RRD 时序文件与关系数据库 | SQL 样本、保留天数清理、查询时聚合 |
| 图表 | RRD 绘图与配置模板 | 本地 Canvas 双向流量曲线、时间选择、拖动缩放 |
| 告警 | 依赖扩展生态与具体配置 | 可用性、CPU/内存、接口利用率，确认与恢复 |
| 管理 | 多角色、插件、复杂模板 | 单管理员、简化参数、凭据加密 |

这是独立实现，没有复制 Cacti PHP 代码；uPlot 使用原始发布资源并保留 MIT 许可。SQL 时序存储便于运维，但不具备 RRD 固定体积特性；应按接口数、采集间隔、保留时间规划磁盘。

## 数据正确性

接口流量为相邻字节计数器差值乘8除以实际秒数，单位 bps，方向以被监控接口为准。首次采样、重启、计数减少、间隔超过配置周期3倍时不计算流量；使用字符串保存完整64位计数，避免浮点精度丢失。SNMP 要求 IF-MIB 64位计数器，不猜测32位回绕。

历史查询按时间桶平均，图表空缺保持为空；峰值取桶内原始最大值。当前值表示最后一个时间桶的平均值。接口利用率取入、出方向较大值除以接口速率，速率未知时不计算利用率告警。TCP 延迟为建连耗时；本机/SNMP 延迟为采集耗时。

## 边界

gNMI 已增加只读 Capabilities/Get CONFIG/STATE 周期采集、OpenConfig 接口计数器图表和加密配置快照；以下“标准 gRPC 服务探测”指独立的健康检查设备类型。流式 gNMI Subscribe 仍未实现。gNMI 已通过模拟服务器测试，实际交换机需按其厂商模型与访问权限联调。

首版不含 SNMPv3、Trap、厂商 CPU OID 模板、分布式采集、高可用、自动迁移 Cacti 历史数据、多用户权限或通知渠道。gRPC 当前为标准 `grpc.health.v1.Health/Check` 服务探测，不执行任意业务 RPC，也不提供 gRPC-Web、流式 gNMI 或跳过证书校验。128台设备是输入限制，不是已验证的性能承诺。采集并发8，SNMP单设备25秒超时；接口过多可能超时，应关闭无关接口或后续增加批量采集。当前没有真实 SNMP 硬件联调记录。数据库支持来自 SQLAlchemy 方言，已验证 SQLite；PostgreSQL/MySQL 需部署环境验证。
