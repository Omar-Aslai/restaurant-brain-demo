import { defineConfig } from "vite";

// Plain HTML/CSS/JS, no framework. css/ and js/ live in public/ so Vite serves them
// as-is in dev and copies them untouched on build (the scripts are classic, loaded in
// order from index.html).
export default defineConfig({
  server: { port: 5173 },
});
