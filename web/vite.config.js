import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// VITE_STATIC=1: the GitHub Pages build (relative paths, separate folder so the local web/dist stays as it is)
const STATIC = process.env.VITE_STATIC === "1";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: STATIC ? "./" : "/",
  build: { outDir: STATIC ? "dist-static" : "dist" },
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
});
