import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/servers": "http://127.0.0.1:8000",
      "/sessions": "http://127.0.0.1:8000",
      "/openapi.json": "http://127.0.0.1:8000",
      "/api/operator": "http://127.0.0.1:8000",
    },
  },
  test: {
    environment: "jsdom",
    globals: false,
    setupFiles: ["./src/__tests__/setup.ts"],
    css: { include: /\?raw$/ },
  },
});
