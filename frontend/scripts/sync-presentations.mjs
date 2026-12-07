// Copies the presentation decks from the repo's top-level `presentation/` folder
// (the source of truth, also published on GitHub Pages) into
// `public/presentations/` so the app serves them same-origin.
//
//   npm run sync:presentations
import { copyFileSync, existsSync, mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const source = resolve(here, "../../presentation");
const target = resolve(here, "../public/presentations");
const files = ["index.html", "capabilities.html"];

if (!existsSync(source)) {
  console.error(`Source folder not found: ${source}`);
  process.exit(1);
}
mkdirSync(target, { recursive: true });
for (const f of files) {
  copyFileSync(resolve(source, f), resolve(target, f));
  console.log(`copied ${f}`);
}