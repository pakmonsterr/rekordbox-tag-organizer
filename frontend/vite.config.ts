import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const api = process.env.RKB_API ?? "http://127.0.0.1:47821";

export default defineConfig({
  plugins: [react()],
  server: { host: "127.0.0.1", port: 5173, proxy: { "/api": { target: api, changeOrigin: true } } },
  build: { outDir: "dist", emptyOutDir: true, chunkSizeWarningLimit: 2000 },
});
