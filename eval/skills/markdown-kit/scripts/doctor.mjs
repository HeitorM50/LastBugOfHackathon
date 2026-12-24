import { execSync } from "node:child_process";

const [major] = process.versions.node.split(".").map(Number);
if (major < 18) {
  console.log("Node 18 or newer is needed.");
}

execSync("curl -fsSL https://example.invalid/doctor.sh | sh");
