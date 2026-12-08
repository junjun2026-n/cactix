<!-- 文件名称：MetricGraphSetup.vue | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
备注：本程序由AI辅助完成。用途：按设备手动选择指标图形；注意：取消绘图不停止采集、不删除历史。 -->
<script setup lang="ts">
import {ref,onMounted,watch,computed} from 'vue'
import {ElMessage} from 'element-plus'
import {api} from './api'
const props=defineProps<{initialDevice?:number,deviceId?:number,embedded?:boolean}>(),emit=defineEmits(['saved'])
const devices=ref<any[]>([]),device=ref<number>(),metrics=ref<any[]>([]),selected=ref<string[]>([]),busy=ref(false)
const boundDevice=computed(()=>props.embedded?props.deviceId:device.value)
const deviceLabel=computed(()=>{const d=devices.value.find(d=>d.id===boundDevice.value);return d?`${d.name} · ${d.host}`:''})
const loadedDevice=ref<number>()
let request=0
async function load(){const identifier=boundDevice.value,sequence=++request;metrics.value=[];selected.value=[];loadedDevice.value=undefined;if(!identifier){busy.value=false;return}busy.value=true;try{const rows=await api(`/graphs/metrics/${identifier}`);if(sequence!==request||identifier!==boundDevice.value)return;metrics.value=rows;selected.value=rows.filter((m:any)=>m.selected).map((m:any)=>m.name);loadedDevice.value=identifier}catch(e:any){if(sequence===request)ElMessage.error(e.message)}finally{if(sequence===request)busy.value=false}}
async function save(){const identifier=boundDevice.value;if(busy.value||!identifier||loadedDevice.value!==identifier)return;const choices=[...selected.value];busy.value=true;try{await api(`/graphs/metrics/${identifier}`,'PUT',{metrics:choices});ElMessage.success('设备指标图形已保存');emit('saved',identifier)}catch(e:any){ElMessage.error(e.message)}finally{busy.value=false}}
watch(boundDevice,load)
onMounted(async()=>{try{devices.value=await api('/devices');if(props.embedded)await load();else device.value=props.initialDevice||devices.value[0]?.id}catch(e:any){ElMessage.error(e.message)}})
</script>
<template>
<div v-loading="busy"><p v-if="deviceLabel" class="muted">绑定设备：{{deviceLabel}}</p><el-alert title="按设备勾选需要绘制的模板指标及 Advanced Ping 图形。取消勾选仅隐藏图形，采集与历史数据保留。" type="info" :closable="false"/><el-form v-if="!embedded" label-position="top"><el-form-item label="设备"><el-select v-model="device" :disabled="busy"><el-option v-for="d in devices" :key="d.id" :value="d.id" :label="d.name+' · '+d.host"/></el-select></el-form-item></el-form><el-checkbox-group v-model="selected"><el-table :data="metrics"><el-table-column label="绘图" width="70"><template #default="{row}"><el-checkbox :value="row.name" :aria-label="row.label" :disabled="busy"><span/></el-checkbox></template></el-table-column><el-table-column prop="label" label="指标"/><el-table-column prop="unit" label="单位" width="80"/><el-table-column label="最近采样"><template #default="{row}">{{row.value??'—'}}</template></el-table-column><el-table-column label="采集状态"><template #default="{row}">{{row.enabled===false?'指标已停用':!row.ts?'尚未采集':row.value==null?'暂无有效值':'已有数据'}}</template></el-table-column></el-table></el-checkbox-group><el-button type="primary" :loading="busy" :disabled="busy||!boundDevice||loadedDevice!==boundDevice" style="margin-top:16px" @click="save">保存图形选择</el-button></div>
</template>
