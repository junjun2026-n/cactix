<!-- 文件名称：BillingGraphs.vue | 生成/修改日期：2026-11-30 | 版本：v0.261115 | 作者：JUN
备注：本程序由AI辅助完成。用途：按端口创建95带宽图形；注意：移除95图形不删除端口流量历史。 -->
<script setup lang="ts">
import {onMounted,ref} from 'vue'
import {ElMessage,ElMessageBox} from 'element-plus'
import {api} from './api'
import TrafficGraph from './TrafficGraph.vue'
const devices=ref<any[]>([]),ports=ref<any[]>([]),graphs=ref<any[]>([]),device=ref<number>(),hours=ref(720),busy=ref(false)
const form=ref<any>({interface_id:undefined,direction:'max',bucket_minutes:5})
let request=0
async function run(fn:()=>Promise<void>){busy.value=true;try{await fn()}catch(error:any){if(error!=='cancel'&&error!=='close')ElMessage.error(error.message||'操作失败')}finally{busy.value=false}}
async function loadPorts(){const sequence=++request;const selected=device.value;ports.value=[];const rows=selected?await api(`/devices/${selected}/interfaces`):[];if(sequence!==request)return;ports.value=rows.filter((port:any)=>port.enabled);if(!ports.value.some(port=>port.id===form.value.interface_id))form.value.interface_id=undefined}
async function load(){devices.value=await api('/devices');graphs.value=await api('/billing/graphs');device.value??=devices.value[0]?.id;await loadPorts()}
async function save(){await loadPorts();if(!form.value.interface_id)throw new Error('请选择已采集并创建图形的端口');await api('/billing/graphs','PUT',form.value);graphs.value=await api('/billing/graphs');ElMessage.success('95带宽图形已保存，可在本页和图形管理中查看')}
async function edit(graph:any){device.value=graph.device_id;form.value={...graph.billing};await loadPorts()}
async function remove(graph:any){await ElMessageBox.confirm('移除该端口的95带宽图形？普通流量图和采样历史保留。','移除95图形');await api('/billing/graphs/'+graph.id,'DELETE');graphs.value=await api('/billing/graphs')}
onMounted(()=>run(load))
</script>
<template>
<div v-loading="busy">
<el-alert title="为端口创建95带宽统计图：按时间桶取流量均值，剔除最高5%后绘制95带宽线。缺失采样不补零，覆盖不足时结果仅供参考。" type="info" :closable="false"/>
<el-form label-position="top"><div class="form-grid">
<el-form-item label="设备"><el-select v-model="device" @change="form.interface_id=undefined;run(loadPorts)"><el-option v-for="item in devices" :key="item.id" :value="item.id" :label="item.name"/></el-select></el-form-item>
<el-form-item label="计费图形端口"><el-select v-model="form.interface_id" placeholder="仅显示已采集并创建图形的端口"><el-option v-for="port in ports" :key="port.id" :value="port.id" :label="port.name"/></el-select></el-form-item>
<el-form-item label="统计方向"><el-select v-model="form.direction"><el-option value="in" label="入站"/><el-option value="out" label="出站"/><el-option value="max" label="每桶入出较大值"/></el-select></el-form-item>
<el-form-item label="采样桶（分钟）"><el-input-number v-model="form.bucket_minutes" :min="1" :max="60"/></el-form-item>
</div><el-button type="primary" :disabled="!form.interface_id" @click="run(save)">创建 / 更新95图形</el-button></el-form>
<div class="extension-actions"><el-select v-model="hours"><el-option v-for="[value,label] in [[24,'24小时'],[168,'7天'],[720,'30天']]" :key="value" :value="value" :label="label"/></el-select><el-button @click="run(load)">刷新图形列表</el-button></div>
<div class="graph-grid"><article v-for="graph in graphs" :key="graph.id" class="graph-card"><div class="graph-card-heading"><b>{{graph.title}}</b><el-button link @click="run(()=>edit(graph))">编辑</el-button><el-button link type="danger" @click="run(()=>remove(graph))">移除95图形</el-button></div><small class="muted">{{graph.host}} · {{graph.billing.bucket_minutes}}分钟采样桶 · {{({in:'入站',out:'出站',max:'入出较大值'} as any)[graph.billing.direction]}}</small><TrafficGraph :graph="graph" :hours="hours"/></article></div>
<el-empty v-if="!graphs.length" description="尚未创建95带宽图形，请选择端口后创建"/>
</div>
</template>
