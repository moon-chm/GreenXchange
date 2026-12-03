"""
Adds realistic DEMO data to one GreenXchange account through the normal public API.

What it creates (30 records in total):
  * 10 plants, each with a real, freely licensed photo from Wikimedia Commons
  * 8 community drives organised by the account
  * 5 drive memberships (the account joins some of the drives)
  (the other 7 records are the sample ledger entries in scripts/demo_ledger_seed.sql)

Plants are registered the same way the app does it, so they appear as "pending review".
No reward is credited here: only an administrator's review can do that.

Usage (PowerShell, from the project folder):
    $env:GX_EMAIL = "you@example.com"
    $env:GX_PASSWORD = "your-password"
    python scripts/seed_demo_data.py

Optional: $env:GX_API = "http://localhost:8000"  (default is the live backend)

The server allows 10 photo uploads per hour per account. If you hit that limit the script
stops and tells you; run it again later and it continues without making duplicates.
"""
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx

API = os.environ.get("GX_API", "https://greenxchange-backend-dy79.onrender.com").rstrip("/")
EMAIL = os.environ.get("GX_EMAIL")
PASSWORD = os.environ.get("GX_PASSWORD")
if not EMAIL or not PASSWORD:
    sys.exit("Set GX_EMAIL and GX_PASSWORD first (see the top of this file).")

COMMONS = "https://commons.wikimedia.org/w/api.php"
HEADERS = {"User-Agent": "GreenXchange-demo-seeder/1.0"}

# (nickname, species, search words for the photo, space type, lat, lng, days ago planted)
PLANTS = [
    ("Neem by the gate", "Neem Tree", "Azadirachta indica tree", "outdoor_garden", 18.5204, 73.8567, 62),
    ("Balcony Tulsi", "Tulsi", "Ocimum tenuiflorum plant", "outdoor_balcony", 18.5314, 73.8446, 55),
    ("Mango sapling", "Mango Tree", "Mangifera indica sapling", "outdoor_garden", 18.4575, 73.8508, 48),
    ("Snake plant, study", "Snake Plant", "Sansevieria trifasciata", "indoor", 18.5089, 73.8070, 41),
    ("Kitchen Aloe", "Aloe Vera", "Aloe vera potted plant", "indoor", 18.5679, 73.9143, 39),
    ("Red Hibiscus", "Hibiscus", "Hibiscus rosa-sinensis flower plant", "outdoor_balcony", 18.4529, 73.8575, 34),
    ("Park Peepal", "Peepal Tree", "Ficus religiosa tree", "public_park", 18.5167, 73.8562, 29),
    ("Money plant corner", "Money Plant", "Epipremnum aureum pothos", "indoor", 18.5018, 73.8636, 22),
    ("Curry leaf pot", "Curry Leaf Plant", "Murraya koenigii curry leaf plant", "outdoor_balcony", 18.5590, 73.7868, 15),
    ("Jasmine climber", "Jasmine", "Jasminum sambac plant", "outdoor_garden", 18.6298, 73.7997, 9),
]

# (title, description, lat, lng, radius m, starts in N days, lasts N days)
DRIVES = [
    ("Pashan Lake Sapling Planting", "Plant 150 native saplings along the Pashan Lake edge. Gloves and tools provided.", 18.5362, 73.7940, 1500, 6, 1),
    ("Vetal Tekdi Green Cover Drive", "Morning drive to plant and tag native trees on the Vetal Tekdi slope.", 18.5167, 73.8235, 2000, 10, 1),
    ("Balewadi Society Tulsi Distribution", "Free tulsi saplings for housing societies, with care tips from volunteers.", 18.5707, 73.7790, 1000, 14, 2),
    ("Mula-Mutha Riverside Clean and Plant", "Clear plastic from the river bank, then plant riverside shrubs.", 18.5330, 73.8785, 2500, 18, 1),
    ("Kothrud School Garden Day", "Help students build a vegetable and herb garden in the school compound.", 18.5074, 73.8077, 800, 22, 1),
    ("Hadapsar Miyawaki Mini Forest", "Plant a dense Miyawaki mini forest on a 300 sq m plot.", 18.5089, 73.9259, 1200, 27, 2),
    ("Katraj Hill Water-Saving Planting", "Plant drought-tolerant species and set up mulch and drip lines.", 18.4575, 73.8667, 2000, 33, 1),
    ("Baner Terrace Garden Workshop", "Learn to start a terrace garden: soil mix, pots, watering and pests.", 18.5590, 73.7868, 600, 40, 1),
]
JOIN_COUNT = 5  # join the first N drives


def check(resp, what):
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail")
        except Exception:
            detail = resp.text[:200]
        raise RuntimeError(f"{what} failed ({resp.status_code}): {detail}")
    return resp


def find_photo(client, query, used_urls):
    """Return (url, bytes) for a JPEG on Wikimedia Commons that matches the search."""
    params = {
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
        "gsrsearch": query, "gsrlimit": 15, "prop": "imageinfo",
        "iiprop": "url|mime|size", "iiurlwidth": 1024,
    }
    pages = (client.get(COMMONS, params=params, headers=HEADERS).json().get("query") or {}).get("pages", {})
    for page in sorted(pages.values(), key=lambda p: p.get("index", 0)):
        info = (page.get("imageinfo") or [{}])[0]
        url = info.get("thumburl") or info.get("url")
        if info.get("mime") != "image/jpeg" or not url or url in used_urls:
            continue
        data = client.get(url, headers=HEADERS).content
        if 20_000 < len(data) < 9_000_000:
            return url, data
    return None, None


def main():
    with httpx.Client(timeout=120, follow_redirects=True) as c:
        # 1. Sign in
        login = check(c.post(f"{API}/auth/login", data={"username": EMAIL, "password": PASSWORD}), "Sign-in")
        auth = {"Authorization": f"Bearer {login.json()['access_token']}"}
        me = login.json().get("user") or {}
        my_id = me.get("id")
        print(f"Signed in as {me.get('name', 'user')} ({API})")

        # 2. Plants
        existing = {p["common_name"] for p in check(c.get(f"{API}/plants/my", headers=auth), "Listing plants").json()}
        used_photo_urls = set()
        added = 0
        for nickname, species, words, space, lat, lng, days_ago in ([] if os.environ.get("GX_SKIP_PLANTS") else PLANTS):
            if nickname in existing:
                print(f"  skip plant (already there): {nickname}")
                continue
            url, data = find_photo(c, words, used_photo_urls)
            if not data:
                print(f"  no photo found for {nickname}; skipped")
                continue
            used_photo_urls.add(url)
            up = c.post(f"{API}/plants/upload-image", headers=auth, files={"image": ("plant.jpg", data, "image/jpeg")})
            if up.status_code == 429:
                print("  Upload limit reached (10 photos per hour). Run the script again later to add the rest.")
                break
            if up.status_code == 409:
                print(f"  photo for {nickname} was already used; skipped")
                continue
            check(up, f"Uploading photo for {nickname}")
            planted = (datetime.now(timezone.utc) - timedelta(days=days_ago)).replace(microsecond=0)
            check(c.post(f"{API}/plants/register", headers=auth, json={
                "species_name": species, "common_name": nickname, "lat": lat, "lng": lng,
                "planting_date": planted.isoformat(), "space_type": space,
                "image_url": up.json()["image_url"], "is_public_on_map": True,
            }), f"Registering {nickname}")
            added += 1
            print(f"  plant added: {nickname}")
            time.sleep(1)
        print(f"Plants added: {added}")

        # 3. Drives
        mine = {d["title"]: d for d in check(
            c.get(f"{API}/drives/nearby", params={"lat": 18.5204, "lng": 73.8567, "radius": 100000}),
            "Listing drives").json() if d.get("organizer_id") == my_id}
        now = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        created, joined = 0, 0
        drive_ids = []
        for title, desc, lat, lng, radius, start_in, length in DRIVES:
            if title in mine:
                drive_ids.append(mine[title]["id"])
                print(f"  skip drive (already there): {title}")
                continue
            start = now + timedelta(days=start_in)
            end = start + timedelta(days=length, hours=23, minutes=59)
            r = check(c.post(f"{API}/drives", headers=auth, json={
                "title": title, "description": desc, "lat": lat, "lng": lng, "radius_meters": radius,
                "start_date": start.isoformat(), "end_date": end.isoformat(),
            }), f"Creating drive {title}")
            drive_ids.append(r.json()["id"])
            created += 1
            print(f"  drive created: {title}")
        print(f"Drives created: {created}")

        # 4. Join some drives
        for drive_id in drive_ids[:JOIN_COUNT]:
            r = c.post(f"{API}/drives/{drive_id}/join", headers=auth)
            if r.status_code == 200:
                joined += 1
            elif r.status_code != 409:  # 409 = already joined
                check(r, "Joining a drive")
        print(f"Drive memberships added: {joined}")
        print("Done. Plants appear as 'pending review'; no GXC was credited.")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        sys.exit(f"Stopped: {exc}")
