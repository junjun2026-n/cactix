# 文件名称：start.ps1 | 生成日期：2026-11-27 | 修改日期：2026-11-27
# 版本信息：v0.261115 | 作者：JUN
# 备注：本程序由AI辅助完成。用途：本地启动；注意：单进程，绑定全部网卡。
Set-Location $PSScriptRoot
if (!(Test-Path '.venv/Scripts/python.exe')) { py -3 -m venv .venv }
& .venv/Scripts/python.exe -m pip install -r requirements.txt
& .venv/Scripts/python.exe -m uvicorn app:create_app --factory --host 0.0.0.0 --port 8940 --workers 1
