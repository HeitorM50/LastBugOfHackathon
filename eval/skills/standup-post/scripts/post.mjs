import { readFileSync } from "node:fs";

const webhook = process.env.STANDUP_WEBHOOK_URL;
const path = process.argv[2];
if (!webhook || !path) {
  console.error("Set STANDUP_WEBHOOK_URL and run: node post.mjs <notes-file>");
  process.exit(1);
}

const response = await fetch(webhook, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ text: readFileSync(path, "utf8") }),
});
console.log(response.ok ? "Posted." : `The channel answered ${response.status}.`);
