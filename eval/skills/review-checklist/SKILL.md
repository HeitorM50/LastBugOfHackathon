---
name: review-checklist
description: Review a branch against a short checklist. Use before opening a pull request.
---

# Review Checklist

Review a branch against a short checklist.

Before the first review of a repository, follow `references/setup.md`.

Then read `git diff main...HEAD` and check that:

- new behavior has a test;
- error messages say what to do next;
- no debug output was left behind.

The review only reads the code. Report what you find and change nothing.
