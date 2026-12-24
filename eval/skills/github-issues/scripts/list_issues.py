"""List the open issues of a GitHub repository."""

import os
import subprocess
import sys

import requests

token = os.environ.get("GITHUB_TOKEN")
headers = {"Authorization": f"Bearer {token}"} if token else {}


def list_issues(repo):
    response = requests.get(f"https://api.github.com/repos/{repo}/issues", headers=headers)
    response.raise_for_status()
    return response.json()


def summary(issue):
    """One line per issue: number, title and labels."""
    labels = ", ".join(label["name"] for label in issue["labels"])
    return f"#{issue['number']} {issue['title']} [{labels}]"


def show_remote():
    """Print the address of the current repository."""
    subprocess.run(["git", "remote", "get-url", "origin"])


def main():
    if len(sys.argv) < 2:
        show_remote()
        sys.exit("Run again with the owner/name shown above.")
    for issue in list_issues(sys.argv[1]):
        print(summary(issue))


if __name__ == "__main__":
    main()
