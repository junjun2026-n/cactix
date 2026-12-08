<!-- 文件名称：TrafficGraph.vue | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
备注：本程序由AI辅助完成。用途：接口历史图形与导出；注意：缺失采样保持为空。 -->
<script setup lang="ts">
import {computed,ref,watch,onMounted,onUnmounted,nextTick} from 'vue'
import {ElMessage} from 'element-plus'
import uPlot from 'uplot'
import {api} from './api'
import {bandwidthUnit,formatBandwidth} from './bandwidth'
const props=defineProps<{graph:any,hours:number}>()
const el=ref<HTMLElement>(),loading=ref(false),summary=ref<any>({}),hasData=ref(false),error=ref('')
let plot:uPlot|undefined,resize:ResizeObserver|undefined,request=0,timer:ReturnType<typeof setInterval>
let series:any
const keys=computed(()=>props.graph.billing?['traffic_bps','p95_bps']:props.graph.metric?[props.graph.metric]:['in_bps','out_bps'])
const labels=computed(()=>props.graph.billing?['统计流量','95带宽']:props.graph.metric?[props.graph.interface]:['入站','出站'])
function rate(value:number|null|undefined){if(value==null)return '—';return props.graph.metric?value.toFixed(2)+(props.graph.unit?' '+props.graph.unit:''):formatBandwidth(value)}
function dispose(){resize?.disconnect();plot?.destroy();plot=undefined}
async function load(){const seq=++request;loading.value=true;error.value='';try{
 const end=Date.now()/1000
 const data=await api(props.graph.billing?`/billing/report?interface_id=${props.graph.id}&start=${end-props.hours*3600}&end=${end}`:`/series?device_id=${props.graph.device_id}&interface_id=${props.graph.metric?0:props.graph.id}&metric=${props.graph.metric||'traffic'}&hours=${props.hours}`)
 if(seq!==request)return
 series=data;summary.value=data.summary||{};hasData.value=data.data.slice(1).some((a:any[])=>a.some(v=>v!=null));await nextTick();dispose()
 if(!el.value)return
 plot=new uPlot({width:Math.max(220,el.value.clientWidth),height:230,series:[{},...labels.value.map((label,i)=>({label,value:(_u:any,v:number)=>rate(v),stroke:i?'#5273f5':'#14b8a6',fill:i?'#5273f510':'#14b8a62a',width:props.graph.metric?1.5:1,spanGaps:false}))],axes:[{stroke:'#8b95a7',grid:{stroke:'#f1f3f8'}},{stroke:'#8b95a7',size:78,grid:{stroke:'#f1f3f8'},values:(_,vs)=>vs.map(rate)}],cursor:{drag:{x:true,y:false}}},data.data,el.value)
 resize=new ResizeObserver(()=>{if(plot&&el.value?.clientWidth)plot.setSize({width:el.value.clientWidth,height:230})});resize.observe(el.value)
 }catch(e:any){if(seq===request)error.value=e.message}finally{if(seq===request)loading.value=false}}
function exportCsv(){if(!series){ElMessage.warning('请等待图形加载');return}
 const lines=[['time',...keys.value].join(','),...series.data[0].map((t:number,i:number)=>[new Date(t*1000).toISOString(),...keys.value.map((_,index)=>series.data[index+1][i]??'')].join(','))]
 const url=URL.createObjectURL(new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download=`traffic-${props.graph.id}-${props.hours}h.csv`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
}
watch(()=>[props.graph.id,props.hours,props.graph.billing?.direction,props.graph.billing?.bucket_minutes],load)
watch(bandwidthUnit,()=>plot?.redraw(true,true))
onMounted(()=>{load();timer=setInterval(()=>{if(!document.hidden)load()},30000)})
onUnmounted(()=>{++request;clearInterval(timer);dispose()})
</script>
<template>
 <div class="traffic-graph" v-loading="loading"><div ref="el"/>
 <el-alert v-if="error" :title="error" type="error" :closable="false"/>
 <p v-else-if="!hasData" class="muted">{{graph.metric?'暂无有效指标数据：请确认模板、设备采集状态及指标支持情况。':'暂无有效流量：请确认端口已启用，并等待两次有效采集。'}}</p>
 <p v-if="graph.billing&&series">95带宽：<b>{{rate(series.p95_bps)}}</b> · 有效桶 {{series.valid_buckets}} / {{series.expected_buckets}} · 覆盖率 {{series.coverage.toFixed(2)}}% · 剔除最高 {{series.discarded}} 桶</p>
 <table v-else class="graph-values"><thead><tr><th>{{graph.metric?'指标':'方向'}}</th><th>当前</th><th>平均</th><th>峰值</th></tr></thead><tbody><tr v-for="(key,index) in keys" :key="key"><td>{{labels[index]}}</td><td>{{rate(summary[key]?.last)}}</td><td>{{rate(summary[key]?.average)}}</td><td>{{rate(summary[key]?.peak)}}</td></tr></tbody></table>
 <div class="graph-bottom"><span class="muted">拖动缩放 · 30秒刷新</span><el-button link type="primary" @click="exportCsv">导出 CSV</el-button></div></div>
</template>
