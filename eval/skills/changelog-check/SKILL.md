---
name: changelog-check
description: Check the headings of a changelog. Use before tagging a release.
---

# Changelog Check

Check that the release headings of a changelog follow the team's format.

Run `ruby scripts/check.rb CHANGELOG.md`. It prints each heading that does not follow
the format and changes nothing.
