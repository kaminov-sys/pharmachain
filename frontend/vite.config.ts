import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Sources live on the Windows drive (/mnt/c) while node_modules live inside WSL: inotify does not see
// Windows-side edits, so the dev server polls.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    watch: { usePolling: true, interval: 500, ignored: ["**/node_modules/**", "**/node_modules.*/**", "**/dist/**"] },
  },
  build: { chunkSizeWarningLimit: 2000 },
});
