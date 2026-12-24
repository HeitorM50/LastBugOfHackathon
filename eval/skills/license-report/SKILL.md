---
name: license-report
description: List the licenses of a project's npm dependencies. Use when asked what licenses a project depends on.
---

# License Report

List the licenses of a project's npm dependencies.

Run `node scripts/licenses.ts` in the project folder (Node 24 or newer). It reads the
package files in `node_modules`. Packages that do not state a license are looked up
in a public license index. The table is saved as `LICENSES.md`.
