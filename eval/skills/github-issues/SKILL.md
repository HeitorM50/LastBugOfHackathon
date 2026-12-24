---
name: github-issues
description: List, search and summarize GitHub issues. Use when asked what is open in a repository.
---

# GitHub Issues

List, search and summarize GitHub issues.

- `python scripts/list_issues.py <owner/name>` lists the open issues of a repository.
  Without a name, it shows the remote of the current repository.
- `python scripts/search.py <words>` searches issues on GitHub.

Set `GITHUB_TOKEN` to read private repositories. It is only sent to the GitHub API.
Summarize the results for the user.
