// 文件名称：vite.config.ts | 生成/修改日期：2026-11-27 | 版本：v0.261115 | 作者：JUN
// 备注：本程序由AI辅助完成。用途：Vue开发与构建；注意：构建输出到独立目录。
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
export default defineConfig({plugins:[vue()],base:'/static/ui/',build:{outDir:'../static/ui',emptyOutDir:true,rollupOptions:{output:{manualChunks(id){if(id.includes('node_modules/uplot'))return 'charts';if(id.includes('node_modules'))return 'vendor'}}}},server:{proxy:{'/api':'http://127.0.0.1:8940'}}})
