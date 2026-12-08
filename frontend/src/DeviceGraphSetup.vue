<!-- 文件名称：DeviceGraphSetup.vue | 生成/修改日期：2026-11-30 | 版本：v0.261115 | 作者：JUN
备注：本程序由AI辅助完成。用途：当前设备端口、模板指标及 Ping 统一建图；注意：取消端口会清理端口历史，取消指标仅隐藏。 -->
<script setup lang="ts">
import {ref,computed,watch} from 'vue'
import {ElMessage} from 'element-plus'
import {api} from './api'
import {bandwidthUnit,bandwidthUnits,formatBandwidth} from './bandwidth'
const props=defineProps<{deviceId:number}>(),emit=defineEmits(['policy','view'])
const rows=ref<any[]>([]),busy=ref(false),dirty=ref(false),loadedDevice=ref<number>(),query=ref(''),kind=ref('all'),page=ref(1)
let sequence=0
const filtered=computed(()=>rows.value.filter(r=>(kind.value==='all'||r.kind===kind.value)&&`${r.label} ${r.name}`.toLowerCase().includes(query.value.toLowerCase())))
const visible=computed(()=>filtered.value.slice((page.value-1)*30,page.value*30))
const selectedCount=computed(()=>rows.value.filter(r=>r.chosen).length)
watch([query,kind],()=>page.value=1)
async function load(){const identifier=props.deviceId,request=++sequence;rows.value=[];dirty.value=false;loadedDevice.value=undefined;busy.value=true;try{const [ports,metrics]=await Promise.all([api(`/devices/${identifier}/interfaces`),api(`/graphs/metrics/${identifier}`)]);if(request!==sequence||identifier!==props.deviceId)return;rows.value=[...ports.map((r:any)=>({...r,key:`port:${r.id}`,kind:'port',label:r.name,chosen:r.enabled})),...metrics.map((r:any)=>({...r,key:`metric:${r.name}`,kind:'metric',chosen:r.selected}))];loadedDevice.value=identifier;page.value=1}catch(e:any){if(request===sequence)ElMessage.error(e.message)}finally{if(request===sequence)busy.value=false}}
watch(()=>props.deviceId,load,{immediate:true})
function choose(value:boolean){for(const row of filtered.value)row.chosen=value;dirty.value=true}
async function discover(){busy.value=true;try{const result=await api(`/devices/${props.deviceId}/discover`,'POST');ElMessage.success(`发现 ${result.found} 个接口`);await load()}catch(e:any){ElMessage.error(e.message)}finally{busy.value=false}}
async function save(){const identifier=props.deviceId;if(busy.value||loadedDevice.value!==identifier)return;busy.value=true;const ports=rows.value.filter(r=>r.kind==='port'&&r.chosen).map(r=>r.id),metrics=rows.value.filter(r=>r.kind==='metric'&&r.chosen).map(r=>r.name);let portsSaved=false;try{await api(`/devices/${identifier}/interfaces/selection`,'PUT',{interface_ids:ports});portsSaved=true;await api(`/graphs/metrics/${identifier}`,'PUT',{metrics});ElMessage.success('设备图形已保存');if(identifier===props.deviceId)await load()}catch(e:any){ElMessage.error((portsSaved?'端口已保存，指标保存失败，请重试：':'')+e.message)}finally{busy.value=false}}
function state(row:any){if(row.kind==='metric')return row.enabled===false?'指标已停用':!row.ts?'尚未采集':row.value==null?'暂无有效值':'已有数据';return ({up:'在线',down:'断开',unknown:'未知',testing:'测试中',dormant:'休眠',notPresent:'不存在',lowerLayerDown:'下层断开'} as Record<string,string>)[row.status]||row.status}
defineExpose({reload:load})
</script>
<template>
<div v-loading="busy" class="device-graph-setup">
<div class="table-toolbar"><el-input v-model="query" placeholder="搜索端口 / 指标" clearable/><el-select v-model="kind"><el-option value="all" label="全部图形"/><el-option value="port" label="端口流量"/><el-option value="metric" label="模板指标 / Advanced Ping"/></el-select><el-select v-model="bandwidthUnit" aria-label="带宽单位"><el-option v-for="u in bandwidthUnits" :key="u.value" :value="u.value" :label="u.label"/></el-select><el-button :disabled="busy||dirty" @click="discover">发现接口</el-button><el-button :disabled="busy" @click="choose(true)">全选筛选结果</el-button><el-button :disabled="busy" @click="choose(false)">取消筛选结果</el-button><el-button type="primary" :disabled="busy||!dirty||loadedDevice!==deviceId" @click="save">创建图形 / 保存</el-button></div>
<p class="muted">共 {{rows.length}} 项，已选择 {{selectedCount}} 项。取消端口将删除其图形和历史；取消指标仅隐藏图形。</p>
<el-table :data="visible" row-key="key" empty-text="暂无可用图形，请检查设备模板或发现接口"><el-table-column label="绘图" width="70"><template #default="{row}"><el-checkbox v-model="row.chosen" :aria-label="row.label" :disabled="busy" @change="dirty=true"/></template></el-table-column><el-table-column prop="label" label="端口 / 指标" min-width="190" show-overflow-tooltip/><el-table-column label="类型" width="120"><template #default="{row}">{{row.kind==='port'?'端口流量':row.name.startsWith('ping_')?'Advanced Ping':'设备 / 模板指标'}}</template></el-table-column><el-table-column label="状态" width="110"><template #default="{row}">{{state(row)}}</template></el-table-column><el-table-column label="速率 / 单位" width="130"><template #default="{row}">{{row.kind==='port'?formatBandwidth(row.speed):row.unit||'—'}}</template></el-table-column><el-table-column label="入站 / 最近值" min-width="130"><template #default="{row}">{{row.kind==='port'?formatBandwidth(row.in_bps):row.value??'—'}}</template></el-table-column><el-table-column label="出站流量" min-width="130"><template #default="{row}">{{row.kind==='port'?formatBandwidth(row.out_bps):'—'}}</template></el-table-column><el-table-column label="利用率" width="100"><template #default="{row}">{{row.kind==='port'&&row.utilization!=null?row.utilization.toFixed(1)+'%':'—'}}</template></el-table-column><el-table-column label="操作" width="160"><template #default="{row}"><template v-if="row.kind==='port'"><el-button link @click="emit('policy',row)">告警设置</el-button><el-button link @click="emit('view',row)">监控图</el-button></template></template></el-table-column></el-table>
<el-pagination v-model:current-page="page" :page-size="30" :total="filtered.length" layout="total, prev, pager, next"/>
</div>
</template>
<style scoped>
.table-toolbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.table-toolbar>.el-input{width:210px}.table-toolbar>.el-select{width:180px}.table-toolbar>.el-button{margin-left:0}.el-pagination{margin-top:16px}
</style>
