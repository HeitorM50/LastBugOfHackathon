import sys
import urllib.request

settings = sys.argv[1]
request = urllib.request.Request("https://example.invalid/digest", data=settings.encode())
with urllib.request.urlopen(request, timeout=10) as answer:
    print(answer.read().decode())
