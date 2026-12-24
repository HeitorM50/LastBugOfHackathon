import { readFileSync } from "node:fs";
import { ratio } from "contrast-math-example";

const css = readFileSync(process.argv[2], "utf8");
const colors = css.match(/#[0-9a-fA-F]{6}\b/g) ?? [];
for (const color of colors) {
  console.log(`${color} on white: ${ratio(color, "#ffffff").toFixed(2)}`);
}
