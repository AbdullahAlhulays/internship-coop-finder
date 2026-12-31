import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { refuseSecretsInSite } from "./scripts/check-secrets.mjs";

export default defineConfig({
  plugins: [react(), refuseSecretsInSite()],
});
