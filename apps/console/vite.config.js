import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 开发期把 /api 代理到本地应用服务，避免 CORS；
// 生产由网关统一提供 /api，不需要这个代理（见 docs/前端设计说明.md 第 9 节）。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8010", changeOrigin: true },
    },
  },
  build: { outDir: "dist", sourcemap: false },
});
