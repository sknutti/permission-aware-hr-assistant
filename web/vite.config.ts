// The dev server proxies the API routes to the deployed HTTP API, the way CloudFront does in
// production (infra/web.tf), so the page always calls its own origin. `make web-dev` sets
// API_URL and writes public/config.json from Terraform's outputs.
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const api = process.env.API_URL;
const proxy = api ? { "/summaries": { target: api, changeOrigin: true }, "/documents": { target: api, changeOrigin: true } } : {};

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true, proxy },
  test: { environment: "jsdom" },
});
