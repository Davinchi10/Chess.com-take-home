"""Download Titled Tuesday games (5+0 era) from the Chess.com Published Data API.

Requests are made one at a time, and each finished round is cached in data/raw/,
so an interrupted run can simply be restarted. Move text is dropped before
caching: it is post-game information and makes up most of the download.
"""
import argparse
import datetime as dt
import gzip
import json
import re
import time
from pathlib import Path

import requests

API = "https://api.chess.com/pub"
RAW = Path(__file__).resolve().parents[1] / "data" / "raw"
EVENTS_FILE = RAW / "events.json"
FIRST_5_0_EVENT = dt.date(2025, 9, 2)  # Titled Tuesday moved from 3+1 to 5+0
# Frequent participants; the union of their tournament lists gives the events.
SEED_PLAYERS = ["hikaru", "jefferyx", "nikotheodorou", "umuterdemgunduz"]
SLUG = re.compile(r"titled-tuesday.*-([a-z]+-\d{2}-\d{4})-\d+$")

session = requests.Session()
session.headers["User-Agent"] = "titled-tuesday-research/1.0"


def get(url, tries=5):
    for attempt in range(tries):
        try:
            r = session.get(url, timeout=60)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (404, 410):
                raise FileNotFoundError(url)
            problem = f"HTTP {r.status_code}"
        except (requests.RequestException, ValueError) as e:
            problem = repr(e)
        time.sleep(5 * 2**attempt)
    raise RuntimeError(f"giving up on {url}: {problem}")


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt") as f:
        json.dump(obj, f)
    tmp.replace(path)


def discover(until):
    if EVENTS_FILE.exists():
        return json.loads(EVENTS_FILE.read_text())
    events = {}
    for player in SEED_PLAYERS:
        for t in get(f"{API}/player/{player}/tournaments")["finished"]:
            slug = t["@id"].split("/")[-1]
            m = SLUG.search(slug)
            if m:
                day = dt.datetime.strptime(m[1], "%B-%d-%Y").date()
                if FIRST_5_0_EVENT <= day <= until:
                    events[slug] = day.isoformat()
    ordered = [{"slug": s, "date": d} for s, d in sorted(events.items(), key=lambda x: x[1])]
    RAW.mkdir(parents=True, exist_ok=True)
    EVENTS_FILE.write_text(json.dumps(ordered, indent=1))
    return ordered


def trim(game):
    """Keep every field except the moves; retain only the PGN headers."""
    game = dict(game)
    game["pgn_headers"] = dict(re.findall(r'^\[(\w+) "(.*)"\]$', game.pop("pgn", ""), re.M))
    return game


def collect_event(slug):
    base = f"{API}/tournament/{slug}"
    info_path = RAW / slug / "event.json.gz"
    if info_path.exists():
        with gzip.open(info_path, "rt") as f:
            info = json.load(f)
    else:
        info = get(base)
        save(info_path, info)
    for url in info["rounds"]:
        path = RAW / slug / f"round_{int(url.split('/')[-1]):02d}.json.gz"
        if path.exists():
            continue
        try:
            games = [trim(g) for group in get(url)["groups"] for g in get(group)["games"]]
        except FileNotFoundError as err:
            # Later rounds need this one for ratings and scores, so stop here.
            return f"PARTIAL, stopped before {path.name[:8]}: 404 {err}"
        save(path, games)
    return "ok"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--until", type=dt.date.fromisoformat, default=dt.date(2026, 12, 22))
    p.add_argument("--only", help="collect only events whose slug contains this text")
    args = p.parse_args()
    events = [e for e in discover(args.until) if not args.only or args.only in e["slug"]]
    start, failed = time.time(), []
    for i, e in enumerate(events, 1):
        try:
            status = collect_event(e["slug"])
        except (RuntimeError, FileNotFoundError) as err:
            failed.append(e["slug"])
            status = f"FAILED {err}"
        print(f"[{i}/{len(events)}] {e['date']} {status} ({time.time() - start:.0f}s)", flush=True)
    if failed:
        raise SystemExit(f"{len(failed)} events incomplete, rerun to retry: {failed}")


if __name__ == "__main__":
    main()
