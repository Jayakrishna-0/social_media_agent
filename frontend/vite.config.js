import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The built app is served by FastAPI at / (same origin, so the login cookie and the CSP 'self' rules still apply).
// `npm run dev` proxies the API to uvicorn so hot reload works too.
export default defineConfig({
  base: "/",
  plugins: [react()],
  build: { outDir: "dist", assetsInlineLimit: 0 },
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8000" } },
});
