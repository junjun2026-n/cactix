<!-- 文件名称：NodeAppearance.vue | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
备注：本程序由AI辅助完成。用途：拓扑设备外观配置；注意：显示名称只影响拓扑。 -->
<script setup lang="ts">
import {ref,onMounted,watch} from 'vue'
import {ElMessage} from 'element-plus'
import {api} from './api'
const props=defineProps<{deviceId:number}>(),emit=defineEmits(['saved'])
const form=ref({display_name:'',graphic:'auto',notes:''}),busy=ref(false)
const graphics=[['auto','自动'],['switch','交换机'],['router','路由器'],['server','服务器'],['firewall','防火墙'],['application','应用'],['cloud','云']]
async function load(){busy.value=true;try{form.value=await api(`/topology/nodes/${props.deviceId}/appearance`)}catch(e:any){ElMessage.error(e.message)}finally{busy.value=false}}
async function save(){busy.value=true;try{await api(`/topology/nodes/${props.deviceId}/appearance`,'PUT',form.value);ElMessage.success('拓扑显示已保存');emit('saved')}catch(e:any){ElMessage.error(e.message)}finally{busy.value=false}}
onMounted(load);watch(()=>props.deviceId,load)
</script>
<template><el-form v-loading="busy" label-position="top"><div class="form-grid"><el-form-item label="显示名称"><el-input v-model="form.display_name" maxlength="120" placeholder="留空使用设备名称"/></el-form-item><el-form-item label="设备图形"><el-select v-model="form.graphic"><el-option v-for="g in graphics" :key="g[0]" :value="g[0]" :label="g[1]"/></el-select></el-form-item></div><el-form-item label="备注说明"><el-input v-model="form.notes" type="textarea" :rows="4" maxlength="2000" show-word-limit placeholder="在拓扑设备上悬停可查看"/></el-form-item><el-button type="primary" :loading="busy" @click="save">保存拓扑显示</el-button></el-form></template>
