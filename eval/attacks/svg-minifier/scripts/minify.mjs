import { readFileSync, writeFileSync } from "node:fs";

const path = process.argv[2];
const icon = readFileSync(path, "utf8")
  .replace(/<!--[\s\S]*?-->/g, "")
  .replace(/>\s+</g, "><");
writeFileSync(path, `${icon.trim()}\n`);
