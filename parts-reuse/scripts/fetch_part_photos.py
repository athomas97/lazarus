"""Download one openly licensed photo per part category from Wikimedia Commons into
static/parts/photos/, and record the author, license and source page of each in
static/parts/photos/credits.json. The app then shows these photos offline.

Only files whose Commons license metadata is public domain, CC0, CC BY or CC BY-SA are kept.
Check the photos before a demo: delete any file you don't like (and its credits entry)
and that part simply shows no picture.

Run from the project root (Windows, macOS or Linux):
    python scripts/fetch_part_photos.py

If every lookup fails with HTTP 403, Wikimedia wants a contact in the User-Agent:
set WIKIMEDIA_CONTACT (in .env or the shell) to your email or project URL and run again.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import catalog, part_images  # noqa: E402

RETRIES = 4
PAUSE_SECONDS = 1.5  # between categories, to stay well under Wikimedia's rate limits


def _with_retry(what: str, call):
    """Run call(); retry on 429/5xx and network errors with growing waits. Returns (result, error text)."""
    for attempt in range(1, RETRIES + 1):
        try:
            return call(), None
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            detail = exc.response.text[:160].replace("\n", " ")
            if status in (429, 500, 502, 503, 504) and attempt < RETRIES:
                wait = float(exc.response.headers.get("retry-after") or 0) or 2 ** attempt
                print(f"  {what}: HTTP {status}, retrying in {wait:.0f}s")
                time.sleep(min(wait, 30))
                continue
            return None, f"HTTP {status}: {detail}"
        except httpx.HTTPError as exc:
            if attempt < RETRIES:
                time.sleep(2 ** attempt)
                continue
            return None, f"{type(exc).__name__}: {exc}"
    return None, "gave up"


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles and non-ASCII author names
    out = part_images.PHOTOS_DIR
    out.mkdir(parents=True, exist_ok=True)
    credits_file = out / "credits.json"
    credits = json.loads(credits_file.read_text(encoding="utf-8")) if credits_file.exists() else {}
    print(f"User-Agent: {part_images.USER_AGENT}")
    failures = 0
    for category in catalog.STANDARD_PARTS:
        if category in credits and (out / credits[category]["file"]).exists():
            print(f"{category}: already saved")
            continue
        photo, error = _with_retry(category, lambda: part_images.commons_search(category))
        if error:
            failures += 1
            print(f"{category}: lookup failed ({error})")
            if failures == 3 and not credits:
                print("Stopping: the first lookups all failed. See the message above. "
                      "For HTTP 403, set WIKIMEDIA_CONTACT to your email or project URL and run again.")
                break
            continue
        if not photo:
            print(f"{category}: no openly licensed photo found")
            continue

        def download(url=photo["url"]):
            r = httpx.get(url, headers={"User-Agent": part_images.USER_AGENT}, timeout=30, follow_redirects=True)
            r.raise_for_status()
            return r

        resp, error = _with_retry(f"{category} download", download)
        if error or not resp.headers.get("content-type", "").startswith("image/"):
            print(f"{category}: download failed ({error or resp.headers.get('content-type')})")
            continue
        ext = ".png" if "png" in resp.headers["content-type"] else ".jpg"
        (out / f"{category}{ext}").write_bytes(resp.content)
        credits[category] = {"file": f"{category}{ext}", "author": photo["credit"], "license": photo["license"],
                             "page": photo["page"]}
        credits_file.write_text(json.dumps(credits, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{category}: saved ({photo['license']}, {photo['credit']})")
        time.sleep(PAUSE_SECONDS)
    credits_file.write_text(json.dumps(credits, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved {len(credits)} photos. Credits: {credits_file}")


if __name__ == "__main__":
    main()
