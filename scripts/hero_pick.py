#!/usr/bin/env python3
"""The weekly hero ("На фокус"): one title per surface, chosen once a week.

Owner, 2026-12-04: the hero stayed on The Hunger Games long after its premiere week,
because TMDB's trending rank kept it first. The hero now rotates every week (Monday to
Sunday, Sofia dates) on each surface (cinema, theatre, opera and ballet), to a title
worth seeing that week:

  - a premiere this week (PREMIERES, the scraper's premiere dates), or
  - a highly rated film (IMDb from OMDb, else TMDB with enough votes), or
  - a title topical for the season (Christmas titles in December, ...: SEASONS).

A title picked in the last REPEAT_WEEKS weeks on the same surface is not picked again
while anything else qualifies. The pick is kept for the whole week while the title
still plays; it changes when the week turns or the title leaves the programme.

Reads the listings from index.html (FILMS, SHOWTIMES, SHOWS, PERFORMANCES, THEATRES,
PREMIERES, PLINKS) and ratings from tmdb_films.json; writes hero_picks.json:

    {"current": {"week": "2026-11-30", "from": "2026-11-30", "to": "2026-12-06",
                 "cinema": id, "theatre": id, "opera": id},
     "weeks": [{"week": ..., "cinema": ..., "theatre": ..., "opera": ..., "why": {...}}, ...]}

inject_data.py inlines "current" as HERO_WEEK; the app puts that title first on its
surface for the dates from..to (HERO_PINS, the owner's hand-picked range, still wins).

    python3 scripts/hero_pick.py                 # today in Sofia
    python3 scripts/hero_pick.py --today 2026-12-04 --dry-run
"""
import argparse, datetime as dt, json, os, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = pathlib.Path(os.environ.get("SOFIA_HTML", ROOT / "index.html"))
TMDB_JSON = ROOT / "tmdb_films.json"
PICKS = pathlib.Path(os.environ.get("SOFIA_HERO_PICKS", ROOT / "hero_picks.json"))

REPEAT_WEEKS = 8          # no title twice on one surface within this many weeks
KEEP_WEEKS = 26           # history kept in hero_picks.json
HIGH_RATING = 7.3         # "highly rated" (IMDb / TMDB scale)
LOW_RATING = 5.8          # a known rating under this never leads
TMDB_VOTE_MIN = 50        # as the app's TMDB_VOTE_MIN
IMDB_VOTE_MIN = 1000      # an IMDb score on fewer votes is not trusted here
MIN_SCREENINGS = 3        # a film hero should be easy to catch this week
KIDS = ("Детски", "Детска", "Kids")

# Topical titles, by Sofia date (month, day) ranges, inclusive. Keywords are matched,
# lower-case, against the title (strong) and the synopsis (weak). A range may wrap the
# year end. Stems, so "коледн" catches „Коледна история“ and „коледен“.
SEASONS = [
    {"name": "christmas", "from": (11, 25), "to": (1, 7), "title": [
        "коледа", "коледн", "рождеств", "лешникотрошач", "снежната кралица", "гринч",
        "сам вкъщи", "christmas", "xmas", "santa", "nutcracker", "grinch", "snow queen",
        "home alone", "polar express", "polar expres", "дядо мраз", "нова година",
        "new year", "frozen", "замръзналото кралство", "elf", "елф",
        "наистина любов", "love actually", "jingle", "звънчета"],
     "syn": ["коледа", "коледн", "рождество", "дядо коледа", "christmas", "santa claus",
             "nutcracker", "лешникотрошач", "бъдни вечер", "christmas eve"]},
    {"name": "halloween", "from": (10, 20), "to": (10, 31), "title": [
        "хелоуин", "halloween", "вещиц", "witch", "зомби", "zombie", "вампир", "vampire",
        "дракула", "dracula", "франкенщайн", "frankenstein"],
     "syn": ["хелоуин", "halloween"]},
    {"name": "valentine", "from": (2, 7), "to": (2, 14), "title": [
        "свети валентин", "valentine", "ромео и жулиета", "romeo and juliet", "любов", "love"],
     "syn": ["свети валентин", "valentine's"]},
]
# whole words only for these short keys (a stem would catch "elfrida", "свелф...")
WHOLE_WORD = {"elf", "елф", "любов", "love", "frozen", "santa", "witch", "вещиц"}


def const(page, name, default=None):
    m = re.search(rf"^const {name}\s*=\s*(.*?);?\s*$", page, flags=re.M)
    if not m:
        return default
    try:
        return json.loads(m.group(1))
    except ValueError:
        return default


def sofia_today():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("Europe/Sofia")).date()
    except Exception:                                    # no tz database: UTC+2 is close enough
        return (dt.datetime.utcnow() + dt.timedelta(hours=2)).date()


def week_of(day):
    mon = day - dt.timedelta(days=day.weekday())
    return mon, mon + dt.timedelta(days=6)


def in_season(season, day):
    md, a, b = (day.month, day.day), season["from"], season["to"]
    return a <= md <= b if a <= b else (md >= a or md <= b)


def _hit(text, keys):
    text = (text or "").lower()
    for k in keys:
        if k in WHOLE_WORD:
            if re.search(rf"(?<![\w]){re.escape(k)}(?![\w])", text):
                return True
        elif k in text:
            return True
    return False


def seasonal(titles, syns, day):
    """2 when a title names the season, 1 when only a synopsis does, else 0; and the season."""
    for s in SEASONS:
        if not in_season(s, day):
            continue
        if any(_hit(t, s["title"]) for t in titles):
            return 2, s["name"]
        if any(_hit(t, s["syn"]) for t in syns):
            return 1, s["name"]
    return 0, ""


def film_rating(f, tm):
    """IMDb (OMDb, enough votes), else TMDB (enough votes), else None."""
    def votes(v):
        if isinstance(v, (int, float)):
            return v
        m = re.fullmatch(r"\s*([\d.,]+)\s*([KkMm]?)\s*", str(v or ""))
        if not m:
            return None
        n = float(m.group(1).replace(",", ""))
        return n * {"k": 1e3, "m": 1e6}.get(m.group(2).lower(), 1)
    for src in (tm, f):
        im = src.get("imdb")
        if isinstance(im, (int, float)) and im > 0:
            n = votes(src.get("imdbVotes"))
            if n is None or n >= IMDB_VOTE_MIN:
                return float(im)
    tv, tc = tm.get("tmdb_vote"), tm.get("vote_count")
    if isinstance(tv, (int, float)) and isinstance(tc, (int, float)) and tc >= TMDB_VOTE_MIN:
        return float(tv)
    return None


def recent_ids(history, mode, week, n=REPEAT_WEEKS):
    """{id: weeks ago} of the picks on `mode` in the n weeks before `week`."""
    out = {}
    wk = dt.date.fromisoformat(week)
    for e in history:
        try:
            ago = (wk - dt.date.fromisoformat(e.get("week", ""))).days // 7
        except ValueError:
            continue
        if 1 <= ago <= n and e.get(mode):
            out.setdefault(e[mode], ago)
    return out


def choose(cands, recent):
    """The best qualifying candidate not picked recently; else the best not picked
    recently; else the one picked longest ago. cands: [(score, qualifies, id, why)]."""
    if not cands:
        return None
    order = sorted(cands, key=lambda c: (-c[0], c[2]))
    fresh = [c for c in order if c[2] not in recent]
    for pool in ([c for c in fresh if c[1]], fresh):
        if pool:
            return pool[0]
    return max(order, key=lambda c: (recent.get(c[2], 0), c[0]))


def cinema_candidates(page, tmdb, day, mon, sun):
    lo, hi = day.isoformat(), sun.isoformat()
    films = {f["id"]: f for f in const(page, "FILMS", []) if isinstance(f, dict) and f.get("id")}
    prem = const(page, "PREMIERES", {}) or {}
    rows = {}
    for r in const(page, "SHOWTIMES", []) or []:
        if isinstance(r, list) and len(r) >= 4 and lo <= str(r[2]) <= hi:
            n, v = rows.get(r[0], (0, set()))
            rows[r[0]] = (n + len(r[3] or []), v | {r[1]})
    out = []
    for fid, (n, venues) in rows.items():
        f = films.get(fid)
        if not f or n < 1:
            continue
        tm = tmdb.get(fid) if isinstance(tmdb.get(fid), dict) else {}
        r = film_rating(f, tm)
        pdates = [d for d in prem.get("film:" + fid, []) if mon.isoformat() <= d <= hi]
        is_prem = bool(pdates)
        rerelease = "re-release" in fid or "rerelease" in fid
        sea, sname = seasonal([f.get("bg"), f.get("en"), tm.get("en"), tm.get("original_title"), tm.get("tbg")],
                              [f.get("synBg"), f.get("synEn"), tm.get("ov"), tm.get("ovBg")], day)
        if r is not None and r < LOW_RATING:
            sea = 0                                     # a poorly rated Christmas film is no pick
        score = 0.0
        score += {2: 8, 1: 3}.get(sea, 0)
        if is_prem:
            score += 2 if rerelease else 4
        if r is not None:
            score += max(0.0, r - 7.0) * 3 if r >= 7.0 else (-3 if r < LOW_RATING else 0)
        score += min(n, 40) / 20 + min(len(venues), 8) / 8
        tr = tm.get("trend")
        if isinstance(tr, int) and 0 < tr <= 20:
            score += (21 - tr) / 10
        qual = (sea > 0 or is_prem or (r is not None and r >= HIGH_RATING)) and n >= MIN_SCREENINGS
        why = [w for w in (sname and f"seasonal:{sname}", is_prem and "premiere",
                           r is not None and r >= HIGH_RATING and f"rated:{r:g}") if w]
        out.append((round(score, 3), qual, fid, why))
    return out


def show_candidates(page, day, mon, sun, opera):
    lo, hi = day.isoformat(), sun.isoformat()
    kinds = {t.get("id"): t.get("kind") for t in const(page, "THEATRES", []) or [] if isinstance(t, dict)}
    shows = {s["id"]: s for s in const(page, "SHOWS", []) or [] if isinstance(s, dict) and s.get("id")}
    prem = const(page, "PREMIERES", {}) or {}
    plinks = {(r[0], r[1], r[2]) for r in const(page, "PLINKS", []) or [] if isinstance(r, list) and len(r) >= 4}
    perfs = {}
    for p in const(page, "PERFORMANCES", []) or []:
        if not (isinstance(p, list) and len(p) >= 3 and lo <= str(p[1]) <= hi):
            continue
        s = shows.get(p[0])
        if not s or (kinds.get(s.get("theatre")) == "opera") != opera:
            continue
        sale = p[5] if len(p) > 5 else None
        buy = sale not in ("soldout", "notyet") and (not opera or (p[0], p[1], p[2]) in plinks)
        n, b = perfs.get(p[0], (0, 0))
        perfs[p[0]] = (n + 1, b + (1 if buy else 0))
    out = []
    for sid, (n, buy) in perfs.items():
        s = shows[sid]
        genres = s.get("genres") or []
        is_prem = any(mon.isoformat() <= d <= hi for d in prem.get("show:" + sid, []))
        sea, sname = seasonal([s.get("title"), s.get("titleEn"), s.get("subtitle"), s.get("subtitleEn")],
                              [s.get("synBg"), s.get("synEn")], day)
        kids = any(g in KIDS for g in genres) or s.get("theatre") == "kuklen"
        score = {2: 8, 1: 3}.get(sea, 0) + (5 if is_prem else 0) + (1 if "Премиера" in genres else 0)
        score += (1.5 if s.get("badge") else 0) + (1 if len(s.get("reviews") or []) > 1 else 0)
        score += min(n, 6) / 3 + (1 if buy else -4)
        if kids and not sea:
            score -= 2
        qual = (sea > 0 or is_prem or "Премиера" in genres or bool(s.get("badge"))) and buy > 0
        why = [w for w in (sname and f"seasonal:{sname}", is_prem and "premiere",
                           "Премиера" in genres and not is_prem and "new production",
                           s.get("badge") and "badge") if w]
        out.append((round(score, 3), qual, sid, why))
    return out


def pick(page, tmdb, history, day):
    mon, sun = week_of(day)
    week = mon.isoformat()
    prev = next((e for e in history if e.get("week") == week), None)
    cands = {"cinema": cinema_candidates(page, tmdb, day, mon, sun),
             "theatre": show_candidates(page, day, mon, sun, opera=False),
             "opera": show_candidates(page, day, mon, sun, opera=True)}
    entry = {"week": week, "why": {}}
    for mode, cs in cands.items():
        playing = {c[2] for c in cs}
        if prev and prev.get(mode) in playing:            # the week's pick stays while it plays
            entry[mode] = prev[mode]
            entry["why"][mode] = (prev.get("why") or {}).get(mode, [])
            continue
        c = choose(cs, recent_ids(history, mode, week))
        if c:
            entry[mode] = c[2]
            entry["why"][mode] = c[3] or ["most screenings"]
    current = {"week": week, "from": week, "to": sun.isoformat(),
               **{m: entry[m] for m in ("cinema", "theatre", "opera") if entry.get(m)}}
    return entry, current


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", help="Sofia date YYYY-MM-DD (default: today)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    day = dt.date.fromisoformat(a.today) if a.today else sofia_today()
    page = HTML.read_text(encoding="utf-8")
    try:
        tmdb = json.loads(TMDB_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        tmdb = {}
    try:
        state = json.loads(PICKS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    history = [e for e in state.get("weeks") or [] if isinstance(e, dict)]
    entry, current = pick(page, tmdb if isinstance(tmdb, dict) else {}, history, day)
    history = [e for e in history if e.get("week") != entry["week"]] + [entry]
    history = sorted(history, key=lambda e: e["week"])[-KEEP_WEEKS:]
    for m in ("cinema", "theatre", "opera"):
        print(f"  {m:8s} {current.get(m, '-'):50s} {', '.join(entry['why'].get(m, []))}")
    if a.dry_run:
        return 0
    PICKS.write_text(json.dumps({"current": current, "weeks": history}, ensure_ascii=False, indent=1) + "\n",
                     encoding="utf-8")
    print(f"hero picks for the week of {current['week']} -> {PICKS.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
