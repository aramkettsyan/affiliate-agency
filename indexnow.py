"""Tell Bing and other IndexNow search engines that pages changed. Google does not use IndexNow.

  python indexnow.py how-to-price-woodworking-projects-to-sell.html ...   # named pages
  python indexnow.py --sitemap                                           # every page in the live sitemap

Run it after the deploy finishes. The key file is written to the site by generate_site.py.
"""
import json
import re
import sys
import urllib.request
from pathlib import Path

cfg = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8"))
base, key = cfg["base_url"].rstrip("/"), cfg["indexnow_key"]


def main(args):
    if args == ["--sitemap"]:
        req = urllib.request.Request(f"{base}/sitemap.xml", headers={"User-Agent": "Mozilla/5.0"})
        urls = re.findall(r"<loc>([^<]+)</loc>", urllib.request.urlopen(req, timeout=30).read().decode())
    else:
        urls = [f"{base}/{a.lstrip('/')}" for a in args]
    if not urls:
        sys.exit(__doc__)
    body = json.dumps({"host": base.split("//")[1], "key": key,
                       "keyLocation": f"{base}/{key}.txt", "urlList": urls}).encode()
    req = urllib.request.Request("https://api.indexnow.org/indexnow", data=body,
                                 headers={"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(req, timeout=30) as r:  # 200 = accepted, 202 = accepted, key check pending
        print(f"IndexNow: HTTP {r.status} for {len(urls)} urls")


if __name__ == "__main__":
    main(sys.argv[1:])
