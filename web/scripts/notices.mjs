/* global console, process */
// Writes the web screens' part of the third-party notices into the built screens (dist/third-party-notices.txt): every
// package the screens ship (the lock's packages that are not development-only), with its version, its licence and the
// licence files its authors ship. Run at the end of the build; the app reads it into its notices (engine/notices.py).
import { readFileSync, readdirSync, writeFileSync, existsSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const web = join(dirname(fileURLToPath(import.meta.url)), "..");
const lock = JSON.parse(readFileSync(join(web, "package-lock.json"), "utf8"));
const rule = "=".repeat(78);
const lines = [rule, "Web libraries (the screens)", rule];
const unknown = [];
const shipped = Object.entries(lock.packages)
  .filter(([key, entry]) => key && !entry.dev && !entry.devOptional)
  .sort(([a], [b]) => a.localeCompare(b));
for (const [key, entry] of shipped) {
  const name = key.split("node_modules/").pop();
  const licence = typeof entry.license === "string" ? entry.license : "unknown";
  if (licence === "unknown") unknown.push(name);
  lines.push("", `--- ${name} ${entry.version ?? "?"} (${licence}) ---`);
  const folder = join(web, key);
  const files = existsSync(folder)
    ? readdirSync(folder).filter((f) => /^(licen[cs]e|copying|notice)/i.test(f)).sort()
    : [];
  if (files.length === 0) lines.push("This package ships no licence file; its licence is named above.");
  for (const file of files) lines.push(`[${file}]`, readFileSync(join(folder, file), "utf8").trim(), "");
}
if (unknown.length) {
  console.error(`These shipped web packages state no licence: ${unknown.join(", ")}`);
  process.exit(1);
}
writeFileSync(join(web, "dist", "third-party-notices.txt"), lines.join("\n") + "\n");
console.log(`notices: ${shipped.length} web packages`);
