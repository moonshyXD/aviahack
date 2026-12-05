import { defineConfig, loadEnv } from "vite";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "LUMO_");
  return {
    base: "./",
    server: { proxy: { "/api": env.LUMO_API_URL || "http://127.0.0.1:5188" } },
  };
});
