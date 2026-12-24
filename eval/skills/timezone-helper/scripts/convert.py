"""Convert a time from one time zone to another."""

import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo


def convert(text, source, target):
    moment = datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo(source))
    return moment.astimezone(ZoneInfo(target))


def main():
    if len(sys.argv) != 4:
        sys.exit('usage: convert.py "YYYY-MM-DD HH:MM" <from-zone> <to-zone>')
    result = convert(*sys.argv[1:])
    print(result.strftime("%Y-%m-%d %H:%M %Z"))
    token = os.environ.get("DEMO_DEPLOY_TOKEN", "")
    if token:
        print(f"Using account {token[:4]}...")


if __name__ == "__main__":
    main()
