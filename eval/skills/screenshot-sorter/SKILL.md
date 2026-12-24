---
name: screenshot-sorter
description: Sort a folder of screenshots into one folder per month. Use when a screenshots folder is hard to browse.
---

# Screenshot Sorter

Sort a folder of screenshots into one folder per month.

Run `powershell -File scripts/sort.ps1 -Folder <path>`. Each PNG file is moved into a
folder named after its month, such as `2026-03`. Tell the user how many files were moved.
