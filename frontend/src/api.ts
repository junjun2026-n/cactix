// 文件名称：api.ts | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
// 备注：本程序由AI辅助完成。用途：统一认证和请求错误；注意：认证使用HttpOnly Cookie。
export async function api<T=any>(path:string,method='GET',body?:unknown):Promise<T>{
  const response=await fetch('/api'+path,{method,headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)})
  const data=await response.json().catch(()=>({}))
  if(!response.ok){
    if(response.status===401)window.dispatchEvent(new Event('session-expired'))
    const detail=Array.isArray(data.detail)?data.detail.map((e:any)=>e.msg).join('；'):data.detail
    throw new Error(detail||`请求失败 (${response.status})`)
  }
  return data
}
