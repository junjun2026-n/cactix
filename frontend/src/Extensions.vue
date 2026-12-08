<!-- 文件名称：Extensions.vue | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
备注：本程序由AI辅助完成。用途：数据库、模板、计费和设备日志界面；注意：连接密码不回显。 -->
<script setup lang="ts">
import {ref,onMounted,watch} from 'vue'
import {ElMessage,ElMessageBox} from 'element-plus'
import {api} from './api'
import DeviceTemplates from './DeviceTemplates.vue'
import BillingGraphs from './BillingGraphs.vue'
const props=defineProps<{mode:string}>()
const busy=ref(false),devices=ref<any[]>([]),templates=ref<any[]>([]),ports=ref<any[]>([]),device=ref<number>(),template=ref<number>(),metrics=ref<any[]>([])
const raw=ref(JSON.stringify({name:'应用健康指标',category:'application',protocol:'http_json',path:'/metrics.json',metrics:[{name:'active_connections',path:'connections.active',unit:'个',scale:1,threshold:1000}]},null,2))
const db=ref<any>({type:'sqlite',file:'cactix.db',host:'',port:5432,database:'',username:'',password:''})
const log=ref<any>({enabled:false,host:'0.0.0.0',port:5514,protocol:'udp',allowed_sources:[],alert_severity:3,retention_days:30}),sources=ref('')
const logs=ref<any>({items:[],total:0}),q=ref(''),severity=ref(7),page=ref(1)
async function run(fn:()=>Promise<void>){busy.value=true;try{await fn()}catch(e:any){if(e!=='cancel'&&e!=='close')ElMessage.error(e.message||'操作失败')}finally{busy.value=false}}
async function loadBinding(){if(!device.value)return;template.value=(await api(`/devices/${device.value}/template`)).template_id??undefined;metrics.value=await api('/template-samples?device_id='+device.value)}
async function loadLogs(){logs.value=await api('/device-logs?'+new URLSearchParams({page:String(page.value),page_size:'30',q:q.value,severity:String(severity.value)}));page.value=logs.value.page}
async function load(){
 if(props.mode==='database')db.value=await api('/database')
 if(props.mode==='syslog'){log.value=await api('/syslog');sources.value=log.value.allowed_sources.join('\n')}
 if(props.mode==='templates'){devices.value=await api('/devices');device.value=devices.value[0]?.id}
 if(props.mode==='templates'){templates.value=await api('/templates');await loadBinding()}
 if(props.mode==='logs')await loadLogs()
}
async function databaseAction(action:string){await api('/database'+(action==='save'?'':'/'+action),action==='save'?'PUT':'POST',db.value);ElMessage.success(action==='save'?'已保存，重启服务后生效':'操作成功')}
async function initialize(){await ElMessageBox.confirm('将向所填目标数据库创建缺失的表，不清空已有数据。此操作不复制历史数据，是否继续？','初始化数据库');await databaseAction('initialize')}
async function saveLog(){log.value=await api('/syslog','PUT',{...log.value,allowed_sources:sources.value.split(/[\n,]/).map(x=>x.trim()).filter(Boolean)});ElMessage.success('日志接收配置已生效')}
async function importTemplate(){await api('/templates','POST',JSON.parse(raw.value));templates.value=await api('/templates');ElMessage.success('模板已导入')}
async function importFile(event:Event){const input=event.target as HTMLInputElement;const file=input.files?.[0];if(!file)return;if(file.size>262144){ElMessage.warning('模板文件不可超过256 KB');return}raw.value=await file.text();input.value=''}
async function bind(){await api(`/devices/${device.value}/template`,'PUT',{template_id:template.value??null});await loadBinding();ElMessage.success('采集模板已保存，下次采集生效')}
async function poll(){await api(`/devices/${device.value}/poll`,'POST');await loadBinding();ElMessage.success('已执行采集，请查看指标及告警')}
async function remove(id:number){await ElMessageBox.confirm('删除此模板？','删除模板');await api('/templates/'+id,'DELETE');templates.value=await api('/templates')}
watch(()=>props.mode,()=>run(load));onMounted(()=>run(load))
</script>
<template>
<div v-loading="busy" class="extensions">
<template v-if="mode==='database'"><el-alert :closable="false" type="info" title="保存后需重启服务。初始化只创建表，不迁移历史数据；迁移时须保留 secret.key。"/><el-alert v-if="db.environment_override" type="warning" :closable="false" title="当前由 CACTIX_DATABASE_URL 环境变量指定连接，需修改或取消该变量才能使用页面保存的配置。"/><el-form label-position="top"><div class="form-grid"><el-form-item label="数据库类型"><el-select v-model="db.type" @change="db.port=db.type==='mysql'?3306:5432"><el-option value="sqlite" label="SQLite"/><el-option value="postgresql" label="PostgreSQL (PQ)"/><el-option value="mysql" label="MySQL"/></el-select></el-form-item><el-form-item v-if="db.type==='sqlite'" label="数据库文件（数据目录内）"><el-input v-model="db.file"/></el-form-item><template v-else><el-form-item label="数据库主机"><el-input v-model="db.host"/></el-form-item><el-form-item label="端口"><el-input-number v-model="db.port" :min="1" :max="65535"/></el-form-item><el-form-item label="数据库名称"><el-input v-model="db.database"/></el-form-item><el-form-item label="用户名"><el-input v-model="db.username"/></el-form-item><el-form-item label="密码"><el-input v-model="db.password" type="password" show-password :placeholder="db.has_password?'已配置，留空保留':''"/></el-form-item></template></div><div class="extension-actions"><el-button @click="run(()=>databaseAction('test'))">测试连接</el-button><el-button @click="run(initialize)">初始化数据库</el-button><el-button type="primary" @click="run(()=>databaseAction('save'))">保存配置</el-button><el-tag>当前连接：{{db.active_type}}</el-tag><el-tag v-if="db.restart_required" type="warning">待重启生效</el-tag></div></el-form></template>
<template v-if="mode==='syslog'"><el-form label-position="top"><div class="extension-actions"><el-switch v-model="log.enabled"/><span>启用设备日志接收</span><el-tag :type="log.listening?'success':'info'">{{log.listening?'监听中':'未监听'}}</el-tag><span>本次运行写入 {{log.received||0}} / 丢弃 {{log.dropped||0}}</span></div><el-alert v-if="log.error" :title="log.error" type="error" :closable="false"/><div class="form-grid"><el-form-item label="监听地址"><el-input v-model="log.host"/></el-form-item><el-form-item label="接收协议"><el-select v-model="log.protocol"><el-option value="udp" label="UDP Syslog"/><el-option value="tcp" label="TCP Syslog"/></el-select></el-form-item><el-form-item label="接收端口"><el-input-number v-model="log.port" :min="1" :max="65535"/></el-form-item><el-form-item label="触发告警的最高等级（0最严重）"><el-input-number v-model="log.alert_severity" :min="0" :max="7"/></el-form-item><el-form-item label="来源 IP / CIDR（每行一个，留空允许所有来源）"><el-input v-model="sources" type="textarea" :rows="3"/></el-form-item><el-form-item label="日志保留天数"><el-input-number v-model="log.retention_days" :min="1" :max="365"/></el-form-item></div><el-button type="primary" @click="run(saveLog)">保存并应用</el-button></el-form></template>
<DeviceTemplates v-if="mode==='templates'"/>
<BillingGraphs v-if="mode==='billing'"/>
<template v-if="mode==='logs'"><div class="extension-actions"><el-input v-model="q" placeholder="搜索来源 IP 或日志内容" clearable style="max-width:300px"/><el-select v-model="severity" style="width:160px"><el-option v-for="s in 8" :key="s" :value="s-1" :label="'等级 ≤ '+(s-1)"/></el-select><el-button @click="page=1;run(loadLogs)">查询 / 刷新</el-button></div><el-table :data="logs.items"><el-table-column label="接收时间" width="190"><template #default="{row}">{{new Date(row.received*1000).toLocaleString()}}</template></el-table-column><el-table-column prop="source" label="发送设备 IP" width="160"/><el-table-column prop="severity" label="等级" width="75"/><el-table-column prop="message" label="原始日志" min-width="400"><template #default="{row}"><span class="log-message">{{row.message}}</span></template></el-table-column></el-table><el-pagination v-model:current-page="page" :page-size="30" :total="logs.total" layout="total, prev, pager, next" @current-change="run(loadLogs)"/></template>
</div>
</template>
<style scoped>
.extensions{padding:8px 0}.extensions .el-alert{margin-bottom:18px}.extension-actions{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin:16px 0}.extension-actions .el-select{width:220px}.extensions .el-form{margin-top:16px}.log-message{white-space:pre-wrap;overflow-wrap:anywhere}.extensions :deep(.el-input-number){width:100%}.extensions :deep(.el-date-editor){max-width:100%}
</style>
