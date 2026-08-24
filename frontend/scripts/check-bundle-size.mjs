import { readFile, stat } from "node:fs/promises";
import { resolve } from "node:path";

const LIMIT_BYTES = 500 * 1024;
const manifestPath = resolve("dist/.vite/manifest.json");
const manifest = JSON.parse(await readFile(manifestPath, "utf8"));
const entries = Object.entries(manifest).filter(([, item]) => item.isEntry);

if (!entries.length) {
  throw new Error("No se encontró el bundle principal en el manifest de Vite.");
}

async function staticGraphSize(entryKey) {
  const visited = new Set();
  const files = [];

  async function visit(key) {
    if (visited.has(key)) return;
    visited.add(key);
    const chunk = manifest[key];
    if (!chunk) throw new Error(`El manifest referencia un chunk inexistente: ${key}.`);
    if (chunk.file?.endsWith(".js")) {
      const { size } = await stat(resolve("dist", chunk.file));
      files.push({ file: chunk.file, size });
    }
    for (const importedKey of chunk.imports ?? []) await visit(importedKey);
  }

  await visit(entryKey);
  return { files, size: files.reduce((total, file) => total + file.size, 0) };
}

for (const [entryKey] of entries) {
  const graph = await staticGraphSize(entryKey);
  const display = (graph.size / 1024).toFixed(1);
  const detail = graph.files.map(({ file, size }) => `${file}: ${(size / 1024).toFixed(1)} kB`).join(", ");
  if (graph.size >= LIMIT_BYTES) {
    throw new Error(`El grafo JS inicial pesa ${display} kB y supera el límite de 500 kB (${detail}).`);
  }
  console.log(`Grafo JS inicial: ${display} kB (límite: 500 kB; ${detail}).`);
}
