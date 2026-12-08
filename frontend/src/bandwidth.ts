// 文件名称：bandwidth.ts | 生成日期：2026-11-27 | 修改日期：2026-11-27
// 版本：v0.261115 | 作者：JUN
// 备注：本程序由AI辅助完成。用途：共享带宽显示单位；注意：原始采样和CSV始终为bit/s，M/G采用十进制。
import {ref,watch} from 'vue'
export const bandwidthUnits = [
 {value:'auto',label:'自动单位'},
 {value:'bps',label:'bps'},
 {value:'Mbps',label:'Mbps (M)'},
 {value:'Gbps',label:'Gbps (G)'}
]
let saved='auto'
try {saved=localStorage.getItem('cactix.bandwidth-unit')||'auto'} catch {}
export const bandwidthUnit=ref(bandwidthUnits.some(u=>u.value===saved)?saved:'auto')
watch(bandwidthUnit,value=>{try{localStorage.setItem('cactix.bandwidth-unit',value)}catch{}})
export function formatBandwidth(value:number|null|undefined):string {
 if(value==null||!Number.isFinite(value))return '—'
 const unit=bandwidthUnit.value
 if(unit==='bps')return value.toFixed(1)+' bps'
 if(unit==='Mbps')return (value/1e6).toFixed(3)+' Mbps'
 if(unit==='Gbps')return (value/1e9).toFixed(6)+' Gbps'
 for(const [scale,label] of [[1e9,'Gbps'],[1e6,'Mbps'],[1e3,'Kbps']] as const){
  if(Math.abs(value)>=scale)return (value/scale).toFixed(2)+' '+label
 }
 return value.toFixed(1)+' bps'
}
