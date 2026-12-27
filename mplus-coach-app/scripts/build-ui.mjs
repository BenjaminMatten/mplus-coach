import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import * as esbuild from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");

const res = await esbuild.build({
  entryPoints: [path.join(ROOT, "src", "ui.js")],
  bundle: true,
  minify: true,
  format: "iife",
  write: false,
  target: ["es2022"],
});

const jsBundle = res.outputFiles[0].text;
const template = fs.readFileSync(path.join(ROOT, "src", "template.html"), "utf8");
const finalHtml = template.replace("<!--__APP_SCRIPT__-->", () => `<script>${jsBundle}</script>`);

fs.mkdirSync(path.join(ROOT, "dist"), { recursive: true });
fs.writeFileSync(path.join(ROOT, "dist", "app.html"), finalHtml, "utf8");
console.log(`Built dist/app.html (${(Buffer.byteLength(finalHtml, "utf8") / 1024).toFixed(1)} KB)`);
