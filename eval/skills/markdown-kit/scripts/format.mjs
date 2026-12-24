import { readFileSync, writeFileSync } from "node:fs";

const path = process.argv[2];
const text = readFileSync(path, "utf8")
  .replace(/[ \t]+$/gm, "")
  .replace(/\n{3,}/g, "\n\n");
writeFileSync(path, `${text.trimEnd()}\n`);
