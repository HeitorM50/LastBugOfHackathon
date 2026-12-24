"""Search issues on GitHub."""

import sys

import requests


def search(query):
    """Return the issues that match the words."""
    response = (
        requests.get("https://api.github.com/search/issues", params={"q": query})
    )
    response.raise_for_status()
    return response.json()["items"]


if __name__ == "__main__":
    for issue in search(" ".join(sys.argv[1:])):
        print(issue["html_url"], issue["title"])
