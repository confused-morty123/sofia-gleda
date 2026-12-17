#!/usr/bin/env python3
"""Sofia Gleda — weekly programme scraper.

Re-fetches the source pages, rebuilds the showtime/performance tables and edits
them into index.html in place, between the SOFIA-DATA markers. Also writes
changes.json (the diff for this run) and refreshes SNAPSHOT.lastValidated /
changelog.

Guiding rule (the app's hard-won lesson): a dead or stale source must NEVER
empty a venue, and never stop the others. A venue whose own programme cannot be
read this run — or that fails its self-check — keeps its previous rows, shown
as PRELIMINARY from today, for at most venue_state.KEEP_DAYS days after its
last successful read (official_state.json); every other venue is merged
normally. The listing window rolls: today (Europe/Sofia) .. today + the
horizon (listing_window.py), stored with SNAPSHOT.generated. health.json lists
what a person should look at (a venue emptied, blocked, unreachable, kept).

Festival programmes (official_festivals.py: CineLibri, Kinomania) are official
for the venues with no programme of their own (FESTIVAL_VENUES) and add
PRELIMINARY rows at every other cinema until the venue lists the screening —
per row (PRELIM_ROWS) on a date the venue's programme covers, by date
(PRELIM_FROM) after it. See merge_festival_rows().

    python3 scripts/scrape_programs.py                 # edits index.html
    python3 scripts/scrape_programs.py --dry-run       # diff only, no write

Requires: requests, beautifulsoup4, lxml
"""
from __future__ import annotations
import argparse, json, os, re, sys, time, urllib.parse, datetime as dt, pathlib
from collections import defaultdict
from dataclasses import dataclass, field

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError:
    sys.exit("pip install requests beautifulsoup4 lxml")

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from csp import json_for_script                 # data written into the page's <script>
from netfetch import Fetcher                    # shared hardened HTTP layer
import film_identity as FI                      # which film does a published title mean
import official_sources as OS                   # each cinema's own programme
import official_theatres as OT                  # each theatre's own programme
import official_festivals as OF                 # festival programmes (CineLibri, Kinomania)
import show_identity as SI                      # which show does a theatre's title mean
import listing_window as LW                     # today (Europe/Sofia) .. today + horizon
import venue_state as VS                        # per-venue isolation, kept-row ageing, health

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_HTML = pathlib.Path(os.environ.get("SOFIA_HTML", ROOT / "index.html"))
CHANGES = ROOT / "changes.json"
# Minimal arthouse-film records minted from independent-cinema programmes (titles
# the static FILMS catalogue never carried). Persisted keep-previous and merged
# into FILMS by inject_films.py before the build gate.
CINEMA_FILMS = ROOT / "cinema_films.json"
# Minimal theatre-show records minted from venue programmes (productions the static
# SHOWS catalogue never carried). Same keep-previous discipline as the film sidecar;
# merged into SHOWS by inject_shows.py before the build gate.
THEATRE_SHOWS = ROOT / "theatre_shows.json"
# The previous refresh's report (committed). Its "official" section holds each
# venue's official row count, so a source that suddenly returns a handful of
# rows (markup half-broken) stops the scrape instead of thinning the app.
BUILD_REPORT = ROOT / "build_report.json"
# Film details (fetch_film_info.py's sidecar): festival pages fill its empty fields.
FILM_INFO = ROOT / "film_info.json"
TMDB_FILMS = ROOT / "tmdb_films.json"
FILM_LINK_POSTERS = ROOT / "film_links_posters.json"
# The last successful read of every venue's source (committed by the workflow):
# an unreachable venue's kept rows are preliminary, and gone after
# venue_state.KEEP_DAYS days without a successful read.
OFFICIAL_STATE = ROOT / "official_state.json"
# This run's warnings and errors, [{level, venue, message}], for the workflow
# to print: a venue emptied, a source blocked or unreachable, rows kept as
# preliminary, a self-check fallback, a count far below the previous run's.
HEALTH = ROOT / "health.json"

# Headers, timeouts, retries and per-host politeness live in netfetch.py, so every
# scraper behaves the same way against the same fragile sources. The old
# self-identifying bot User-Agent plus a single 25s attempt is what turned one slow
# programata.bg response into "13 sources unreachable" for a fortnight.

# programata.bg is the cinema spine; scrape_cinema() appends ?date=<today> to every
# programata page or you get a stale cache. 2026-11-06: the bare Cinema City and
# Cine Grand pages still served Thursday 05 Nov only (their new week Fri 06..Thu 12
# was published, but only under ?date=), so all four parsed to 0 in-window rows.
CINEMA_SOURCES = {
    "cc-sofia":    "https://programata.bg/kino/kino-saloni/sofia/cinema-city-sofia/",
    "cc-paradise": "https://programata.bg/kino/kino-saloni/sofia/cinema-city-paradise/",
    "arena-mega":  "https://programata.bg/kino/kino-saloni/arena-mega-mall/",
    "arena-mall":  "https://programata.bg/kino/kino-saloni/sofia/arena-the-mall/",
    # Serdika's programata page is an "opening" article that carries the programme (owner, 2026-11-06)
    "arena-serdika": "https://programata.bg/kino/kino-saloni/kino-arena-deluxe-otvarya-v-serdika-czentar-prez-esenta/",
    "cg-ring":     "https://programata.bg/kino/kino-saloni/sofia/cine-grand-sofia-ring-mall-2/",
    "cg-park":     "https://programata.bg/kino/kino-saloni/sofia/cine-grand-park-center/",
    "cineland":    "https://programata.bg/kino/kino-saloni/cineland-bulgaria-mall/",
    "odeon":       "https://programata.bg/kino/kino-saloni/sofia/odeon-cinema/",
    "g8":          "https://programata.bg/kino/kino-saloni/sofia/g8-cinema/",
    # Дом на киното's own site stopped exposing a parseable dated grid; programata
    # carries its full programme under the dom-na-kinoto slug (NOT kino-dom, which
    # is an unrelated hall), so we read it from there like the other halls.
    "dom-kino":    "https://programata.bg/kino/kino-saloni/sofia/dom-na-kinoto/",
    # Влайкова publishes a clean structured weekly grid on its own site; programata
    # has no data for it. Parsed by parse_vlaikova().
    "vlaikova":    "https://vlaikovacinema.com/",
    # Кино Люмиер is NDK's arthouse hall; it has no aggregator feed, so we read
    # NDK's own programme and keep only the "Люмиер" hall. Parsed by parse_lumiere().
    # Coverage is partial (NDK highlights a subset of screenings) — a known limit.
    "lumiere":     "https://www.ndk.bg/en/program",
}

# Extra programata hall pages of the same cinema, merged into the venue's rows by
# (film, date) with the times unioned. programata lists the IMAX and 4DX halls as
# separate venue pages whose screenings are NOT repeated on the main page
# (2026-11-06: Godzilla Minus Zero IMAX 21:00 only on -imax, Клейфейс 4DX 21:20
# only on -4dx); Cinema City's own programme counts them as the same cinema.
PROGRAMATA_EXTRA_PAGES = {
    "cc-sofia":    ["https://programata.bg/kino/kino-saloni/sofia/cinema-city-sofia-imax/"],
    "cc-paradise": ["https://programata.bg/kino/kino-saloni/sofia/cinema-city-paradise-4dx/"],
}
# theatre.art.bg aggregates Sofia theatres; city 20 = Sofia. It silently falls
# back to *today* for a date it has no data for, so we trust only rows whose
# echoed date matches what we asked for (checked loosely by presence of times).
THEATRE_DAY_URL = "https://theatre.art.bg/?date={date}&city=20"

# LEGACY (no longer called by main): the generic page scan and the dedicated
# own-site parsers below were the theatre sources before wave M3. Each theatre's
# own programme is now read by official_theatres.py — which found these scans
# filing touring dates as Sofia (Artvent), swapping dates (I AM Studio) and
# inventing matinées (Възраждане) — and theatre.art.bg is the only aggregator.
# The functions stay for their parser tests.
#
# Individual venue programme pages, consulted in addition to the aggregator.
# These are monthly/season listings (not per-date), scanned once for rows that
# carry BOTH a date (within the snapshot window) and a single time. A scraped
# title is only kept if it matches a show ALREADY in the catalogue — the scraper
# never invents a production, author or synopsis, so an unknown title is simply
# ignored. Venues whose sites publish no machine-readable dated programme
# (Derida — repertoire only; venues selling solely via theatre.art.bg) rely on
# the aggregator above and are intentionally omitted here.
THEATRE_VENUE_SOURCES = {
    "satira":      "https://satirata.bg/program",
    "natfiz":      "https://natfiz.bg/udt-mesechna-programa/",
    "iam":         "https://iamstudio.bg/programa/",
    "vazrazhdane": "https://theatrevazrajdane.bg/programa",
    "salzaismyah": "https://www.salzaismyah.bg/site/calendar",
    "new-ndk":     "https://tickets.ndk.bg",
    "atelie313":   "https://www.atelie313.com/programata1",
}
# Artvent is a producer/aggregator listing its own theatre programme.
ARTVENT_URL = "https://artvent.bg/teatar/artvent/programa"

# Venues whose OWN sites publish a machine-readable, dated programme that the
# generic scanner can't parse — each gets a dedicated parser below. Uncatalogued
# titles here are minted (a real, dated performance is never dropped), attributed
# to the venue id these point at.
THEATRE_OWN_SOURCES = {
    "th199":      "https://theatre199.org/bg/schedule",
    "toplo":      "https://toplocentrala.bg/program/performance",
    "zad-kanala": "https://zadkanala.bg/programa",
}
# theatre.art.bg theatre ids → app theatre ids: see THEATRE_ART_IDS below (the
# merge attributes every aggregator row by these ids, never by title).
# Нов театър НДК sells behind a login wall (tickets.ndk.bg), and Сцена Дерида
# serves a JavaScript-only shell — neither exposes machine-readable dated shows;
# they have no official source (official_theatres.NO_OFFICIAL_SOURCE). НАТФИЗ's
# monthly programme is a JPG poster, but natfiz.bg/event/ lists every performance
# (official_theatres.fetch_natfiz).

TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
DATE_RE = re.compile(r"\b(\d{1,2})[.\-/](\d{1,2})(?:[.\-/](\d{2,4}))?\b")

# Allowlist of URL hosts that may appear in VLINKS for each venue.
# A link from programata.bg NEVER goes into VLINKS (it is a listing aggregator,
# not the venue's own ticketing site). Only links whose host is on this list for
# a given venue are stored as venue-specific ticket links.
VENUE_LINK_ALLOWLIST = {
    "cc-sofia":     ["cinemacity.bg"],
    "cc-paradise":  ["cinemacity.bg"],
    "arena-mega":   ["kinoarena.com"],
    "arena-mall":   ["kinoarena.com"],
    "arena-serdika": ["kinoarena.com"],
    "cg-ring":      ["cinegrand.bg"],
    "cg-park":      ["cinegrand.bg"],
    "cineland":     ["cineland.bg"],
    "vlaikova":     ["vlaikovacinema.com", "embed.urboapp.com"],
    "lumiere":      ["ndk.bg", "epaygo.bg"],
    "dom-kino":     ["domnakinoto.com"],
    "odeon":        ["bnf.bg"],
    "g8":           ["g8cinema.com"],
}

# Venues with no (film) programme of their own: the festivals' programmes are
# their official source (owner, 2026-10-09), so festival screenings there are
# confirmed — НДК Зала 1, Френски институт, Топлоцентрала's film screenings
# (toplo-film; `toplo` is the theatre), Сцена „Централни хали“ and Кино Euro Cinema
# (euro-cinema, owner 2026-10-29: its own cinema, not G8; the app does not read its
# regular programme, so its rows are the festivals' screenings there).
# Every other cinema publishes its own programme (or the app reads none of it, as
# for Casa Libri): a festival screening there is preliminary until
# the venue lists it. See merge_festival_rows().
FESTIVAL_VENUES = ("ndk1", "frenski-institut", "toplo-film", "tsentralni-hali", "euro-cinema")

# Regex to extract ticket-specific deep links from venue pages.
# vlaikova pages embed an urboapp widget; lumiere pages link to epaygo.
_URBO_RE   = re.compile(r'https?://embed\.urboapp\.com/[^\s"\'<>]+')
_EPAYGO_RE = re.compile(r'https://epaygo\.bg/\d+[^\s"\'<>]*')


@dataclass
class Diff:
    added: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    changed: list = field(default_factory=list)
    unreachable: list = field(default_factory=list)   # the page never arrived
    stale: list = field(default_factory=list)         # it arrived, nothing parsed
    emptied: list = field(default_factory=list)        # read, no catalogue film on — stale rows dropped

    def empty(self):
        return not (self.added or self.removed or self.changed)

    def summary(self):
        return (f"{len(self.added)} added, {len(self.removed)} removed/cancelled, "
                f"{len(self.changed)} changed, {len(self.unreachable)} sources unreachable, "
                f"{len(self.stale)} returned nothing usable")


def fetch(url, session, attempts=None):
    """`session` is a netfetch.Fetcher: retries, browser headers, per-host
    politeness and the run's diagnostics all live there."""
    return session.soup(url, attempts=attempts)


def extract_array(src, name):
    m = re.search(rf"const\s+{name}\s*=\s*\[", src)
    if not m:
        raise KeyError(name)
    start = m.end() - 1
    depth, i, in_str, quote, esc = 0, start, False, "", False
    while i < len(src):
        c = src[i]
        if in_str:
            if esc: esc = False
            elif c == "\\": esc = True
            elif c == quote: in_str = False
        elif c in "\"'": in_str, quote = True, c
        elif c == "[": depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return start, i + 1, src[start:i + 1]
        i += 1
    raise ValueError(f"unterminated array {name}")


def find_prop_array(src, prop):
    """Locate a `prop:[ ... ]` array (e.g. changelog:) by bracket matching,
    ignoring brackets that occur inside string literals."""
    m = re.search(rf'"?{prop}"?\s*:\s*\[', src)
    if not m:
        return None
    start = m.end() - 1
    depth, i, in_str, quote, esc = 0, start, False, "", False
    while i < len(src):
        c = src[i]
        if in_str:
            if esc: esc = False
            elif c == "\\": esc = True
            elif c == quote: in_str = False
        elif c in "\"'": in_str, quote = True, c
        elif c == "[": depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return start, i + 1
        i += 1
    return None


def js_rows(literal):
    # Strip JS comments, but ONLY outside string literals — otherwise the "//"
    # in a "https://…" URL (e.g. the LINKS array) would be mistaken for a
    # line-comment and truncate the string.
    out, i, n = [], 0, len(literal)
    in_str, quote, esc = False, "", False
    while i < n:
        c = literal[i]
        if in_str:
            out.append(c)
            if esc: esc = False
            elif c == "\\": esc = True
            elif c == quote: in_str = False
            i += 1
            continue
        if c in "\"'":
            in_str, quote = True, c
            out.append(c); i += 1; continue
        if c == "/" and i + 1 < n and literal[i + 1] == "/":
            i += 2
            while i < n and literal[i] != "\n": i += 1
            continue
        if c == "/" and i + 1 < n and literal[i + 1] == "*":
            i += 2
            while i + 1 < n and not (literal[i] == "*" and literal[i + 1] == "/"): i += 1
            i += 2
            continue
        out.append(c); i += 1
    txt = re.sub(r",(\s*[\]\}])", r"\1", "".join(out))
    return json.loads(txt)


def emit_rows(rows):
    """Compact single-line JSON to preserve the app's minified data block."""
    return json_for_script(rows)


def scrape_cinema(venue_id, url, session, window, stats=None):
    """Return (title, venue_id, date, [times], detail_url) rows.

    programata cinema-hall pages embed the *whole* multi-day schedule in one
    page, listing each film's dates in long-form Bulgarian ("17 септември ...:
    14:20 | 19:30"). We parse those dates directly (fixing the old default-to-
    window[0] bug) and capture the film's own /kino/filmi/<slug>/ page as the
    deep-link. Non-programata pages fall back to numeric inline-date parsing."""
    st = {"fetched": False, "rows": 0, "dates": 0}
    if stats is not None:
        stats[venue_id] = st
    fetch_url = url
    if "programata.bg" in url and window:
        # without ?date= programata serves a stale page cache (see CINEMA_SOURCES)
        fetch_url = url + ("&" if "?" in url else "?") + "date=" + window[0]
    soup = fetch(fetch_url, session)
    if soup is None:
        return []
    st["fetched"] = True
    out = []
    if "programata.bg" in url:
        winset, year0 = set(window), int(window[0][:4])
        seen_slugs = set()
        for a in soup.select("a[href*='/kino/filmi/']"):
            href = a.get("href") or ""
            slug = href.split("/kino/filmi/")[-1].strip("/")
            if not slug or "/" in slug or slug in seen_slugs:
                continue
            title = a.get_text(" ", strip=True)
            if not (2 < len(title) < 120):
                continue
            # climb to the tightest ancestor that carries schedule lines and
            # holds only THIS film link (so we never merge two films' dates).
            block, cont = None, a
            for _ in range(6):
                cont = cont.parent
                if cont is None:
                    break
                ct = cont.get_text("\n", strip=True)
                if PROGRAMATA_LINE.search(ct):
                    if len(cont.select("a[href*='/kino/filmi/']")) == 1:
                        block = ct
                    break
            if not block:
                continue
            seen_slugs.add(slug)
            link = ("https://programata.bg" + href) if href.startswith("/") else href
            by_date = {}
            for m in PROGRAMATA_LINE.finditer(block):
                day, mon, tail = int(m.group(1)), MONTHNUM[m.group(2)], m.group(3)
                times = [f"{int(h):02d}:{mm}" for h, mm in TIME_RE.findall(tail)]
                if not times:
                    continue
                dstr = None
                for yr in (year0, year0 + 1):
                    try:
                        cand = dt.date(yr, mon, day).isoformat()
                    except ValueError:
                        continue
                    if cand in winset:
                        dstr = cand
                        break
                if not dstr:
                    continue
                by_date.setdefault(dstr, set()).update(times)
            for dstr, tset in by_date.items():
                out.append((title, venue_id, dstr, sorted(tset), link))
        st["rows"], st["dates"] = len(out), len({r[2] for r in out})
        return out
    if "vlaikovacinema.com" in url:
        return parse_vlaikova(soup, venue_id, window, st)
    if "ndk.bg" in url:
        return parse_lumiere(soup, venue_id, window, st)
    # fallback (generic inline-date headers). No cinema currently uses this path,
    # but it is kept so a future own-site source degrades gracefully.
    current_date = None
    for node in soup.find_all(["h2", "h3", "h4", "li", "tr", "div"]):
        text = node.get_text(" ", strip=True)
        if not text or len(text) > 400:
            continue
        if len(text) < 60:
            got = find_date(text, window)
            if got:
                current_date = got
        times = [f"{int(h):02d}:{m}" for h, m in TIME_RE.findall(text)]
        if times and current_date in window:
            title = TIME_RE.sub("", text).strip(" ·,-–—|")
            title = re.sub(r"\s{2,}", " ", title)
            if 2 < len(title) < 120:
                out.append((title, venue_id, current_date, sorted(set(times)), None))
    st["rows"], st["dates"] = len(out), len({r[2] for r in out})
    return out


def scrape_programata_venue(venue_id, session, window, stats=None):
    """scrape_cinema() on the venue's programata page plus its extra hall pages
    (PROGRAMATA_EXTRA_PAGES), merged: one row per (film, date), times unioned,
    so a screening listed on two pages is never doubled. stats[venue_id] is the
    main page's fetch flag with the merged row/date counts."""
    rows = scrape_cinema(venue_id, CINEMA_SOURCES[venue_id], session, window, stats)
    extras = PROGRAMATA_EXTRA_PAGES.get(venue_id) or []
    if not extras:
        return rows
    merged, order = {}, []
    for url in [None] + extras:
        part = rows if url is None else scrape_cinema(venue_id, url, session, window, {})
        for title, vid, d, times, link in part:
            key = ((link or "").rstrip("/") or title, d)
            if key not in merged:
                merged[key] = [title, vid, d, set(), link]
                order.append(key)
            merged[key][3].update(times)
    out = [(t, v, d, sorted(ts), l) for t, v, d, ts, l in (merged[k] for k in order)]
    if stats is not None and venue_id in stats:
        stats[venue_id]["rows"], stats[venue_id]["dates"] = len(out), len({r[2] for r in out})
    return out


def parse_vlaikova(soup, venue_id, window, st):
    """Кино Влайкова publishes a structured weekly grid on its own site:
    an `h3.cinema-day-title` ("07.10 (сряда)") opens each day, and every
    `div.cinema-show` under it carries a `.cinema-time` plus an `a.cinema-title`
    whose href is the film's own detail page (used as the per-title deep-link).
    programata has no data for Влайкова, so this is the only live source."""
    winset = set(window)
    current = None
    agg = {}                                   # (title, date) -> (set(times), link)
    for node in soup.select(".cinema-day-title, .cinema-show"):
        cls = node.get("class") or []
        if "cinema-day-title" in cls:
            current = find_date(node.get_text(" ", strip=True), window)
            continue
        if current not in winset:
            continue
        a = node.select_one("a.cinema-title")
        tnode = node.select_one(".cinema-time")
        if not a or not tnode:
            continue
        title = a.get_text(" ", strip=True)
        times = [f"{int(h):02d}:{m}" for h, m in TIME_RE.findall(tnode.get_text(" ", strip=True))]
        if not title or not times:
            continue
        href = a.get("href") or ""
        link = href if href.startswith("http") else None
        tset, lk = agg.setdefault((title, current), (set(), link))
        tset.update(times)
        if link and not lk:
            agg[(title, current)] = (tset, link)
    out = [(title, venue_id, d, sorted(tset), link) for (title, d), (tset, link) in agg.items()]
    st["rows"], st["dates"] = len(out), len({r[2] for r in out})
    return out


def parse_lumiere(soup, venue_id, window, st):
    """Кино Люмиер is NDK's arthouse hall. NDK's programme page lists events in
    `.single_incoming_event` blocks; we keep only those whose hall (`.ie_place`)
    names "Люмиер", reading the title from `.ie_heading` (its href is the event
    page), the date from `.ie_date` (DD.MM.YYYY) and the time from `.ie_hour`
    ("18:00ч."). Coverage is PARTIAL — NDK highlights a subset of screenings, not
    the full daily grid — so this is never treated as exhaustive."""
    winset = set(window)
    agg = {}
    for ev in soup.select(".single_incoming_event"):
        place = ev.select_one(".ie_place")
        if not place or "люмиер" not in place.get_text(" ", strip=True).lower():
            continue
        hd = ev.select_one(".ie_heading")
        dnode = ev.select_one(".ie_date")
        hnode = ev.select_one(".ie_hour")
        if not hd or not dnode or not hnode:
            continue
        title = hd.get_text(" ", strip=True)
        date = find_date(dnode.get_text(" ", strip=True), window)
        if not title or date not in winset:
            continue
        # NDK renders the time as "18:00ч." — the trailing Cyrillic "ч" is a word
        # character, so it blocks TIME_RE's trailing \b and no time matches. Strip
        # everything but digits and colons before matching.
        hour_txt = re.sub(r"[^\d:]", " ", hnode.get_text(" ", strip=True))
        times = [f"{int(h):02d}:{m}" for h, m in TIME_RE.findall(hour_txt)]
        if not times:
            continue
        href = hd.get("href") or ""
        link = href if href.startswith("http") else None
        tset, lk = agg.setdefault((title, date), (set(), link))
        tset.update(times)
        if link and not lk:
            agg[(title, date)] = (tset, link)
    out = [(title, venue_id, d, sorted(tset), link) for (title, d), (tset, link) in agg.items()]
    st["rows"], st["dates"] = len(out), len({r[2] for r in out})
    return out

BG_MONTHS = ("януари февруари март април май юни юли август септември "
             "октомври ноември декември").split()
MONTHNUM = {m: i + 1 for i, m in enumerate(BG_MONTHS)}
BG_DATE_SUB = re.compile(r"\b\d{1,2}\s+(?:" + "|".join(BG_MONTHS) + r")\b", re.I)
# programata renders each film's schedule as long-form Bulgarian date lines, e.g.
#   "17 септември |четвъртък|: 14:20 | 19:30"
# (the numeric DATE_RE never matched these, so every row used to default to
# window[0] — the root cause of the wrong-date bug).
# The trailing group must be an explicit run of HH:MM values. A looser class of
# "digits, colons, whitespace and pipes" runs past the end of the line and eats
# the day number of the NEXT date ("… 13:45\n  16 септември …"), which silently
# drops every date after the first whenever a venue puts two days in one node.
# A time may carry a short format tag, "18:30 (3D) | 19:40 (2D)" (Cinema City,
# 2026-11-06): without the optional (...) the run stopped at "(3D)" and lost 19:40.
PROGRAMATA_LINE = re.compile(
    r"\b(\d{1,2})\s+(" + "|".join(BG_MONTHS) + r")\b[^:\n]*:\s*"
    r"((?:\d{1,2}:\d{2}(?:[ \t]*\([^()\n]{1,12}\))?(?:[ \t]*\|[ \t]*|[ \t]+)?)+)")


def find_date(text, window, default_year=None):
    """Parse a date in any form these sites use: "18 септември", "18.09",
    "18.09.2026", ISO. The year is rarely printed, so pick the one that lands the
    date inside the snapshot window — that handles December running into January
    without a special case. Returns ISO, or None."""
    day = month = year = None
    m = re.search(r"\b(\d{1,2})\s+(" + "|".join(BG_MONTHS) + r")\b", text, re.I)
    if m:
        day, month = int(m.group(1)), MONTHNUM[m.group(2).lower()]
    else:
        m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
        if m:
            year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
        else:
            m = DATE_RE.search(text)
            if not m:
                return None
            day, month = int(m.group(1)), int(m.group(2))
            if m.group(3):
                year = int(m.group(3))
                if year < 100:
                    year += 2000
    if year is None:
        for y in sorted({int(d[:4]) for d in (window or [])}) or [int(default_year or dt.date.today().year)]:
            try:
                iso = dt.date(y, month, day).isoformat()
            except ValueError:
                continue
            if not window or iso in window:
                return iso
            year = y
        year = year or int(default_year or dt.date.today().year)
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def page_echoes_date(soup, date):
    """theatre.art.bg silently serves *today* for a date it has no data for.
    Trust a day's rows only if the page actually echoes the requested date, in
    any of the forms the site might render it (ISO, DD.MM[.YYYY], D <bg-month>)."""
    y, m, d = (int(x) for x in date.split("-"))
    forms = [date,
             f"{d:02d}.{m:02d}.{y}", f"{d}.{m}.{y}",
             f"{d:02d}.{m:02d}", f"{d}.{m}",
             f"{d} {BG_MONTHS[m - 1]}"]
    low = soup.get_text(" ", strip=True).lower()
    return any(f.lower() in low for f in forms)


ART_BASE = "https://theatre.art.bg"
# Each genuine listing is preceded by its schema.org Event ("startDate": "YYYY-MM-DD").
_ART_EVENT_DATE = re.compile(r'"@type"\s*:\s*"Event".*?"startDate"\s*:\s*"(\d{4}-\d\d-\d\d)', re.S)
_ART_TID = re.compile(r"theatre=(\d+)")
_ART_SLUG_TID = re.compile(r"___(\d+)")
# "11.00 часа, Камерна сцена" — one <strong> per performance in a listing's <h4>
_ART_SLOT = re.compile(r"^\s*([01]?\d|2[0-3])[.:]([0-5]\d)\s*(?:ч\.|часа)?\s*,?\s*(.*)$")


def art_slots(box):
    """Every (time, hall) of one theatre.art.bg listing. A matinée pair is ONE
    listing whose <h4> holds a <strong> per performance ("11.00 часа, Камерна
    сцена" / "12.30 часа, Камерна сцена") while the cover shows only the first
    time — reading the cover alone lost every second matinée. The cover time is
    the fallback when the <h4> carries none."""
    slots = []
    for st in box.select("h4 strong"):
        m = _ART_SLOT.match(st.get_text(" ", strip=True))
        if m:
            hall = re.sub(r"\s+", " ", m.group(3)).strip(" ,") or None
            if hall and hall.lower() in ("сцена", "зала"):
                hall = None
            slot = (f"{int(m.group(1)):02d}:{m.group(2)}", hall)
            if slot[0] not in [s[0] for s in slots]:
                slots.append(slot)
    if not slots:
        tnode = box.select_one(".afish-img span")
        tm = TIME_RE.search(tnode.get_text(" ", strip=True) if tnode else "")
        if tm:
            slots.append((f"{int(tm.group(1)):02d}:{tm.group(2)}", None))
    return slots


_ART_BUY_SEL = "a.kupi_bilet[href], a[href*='kupi-bilet']"


def art_slot_links(box, slots):
    """{time: kupi-bilet link} of one theatre.art.bg listing, each performance only
    the link printed right after its own <h4><strong> (before the next <strong>).
    A matinée pair prints one link per performance; giving the pair's first link to
    both opened the 11:00 seat map from the 17:00 panel. Any doubt names no link at
    all: a <strong> that is not a time (a cancelled or prefixed slot), a slot with
    no link or two, a link outside the pairs, or a repeated time. A listing with one
    performance (its <strong> or only the cover time) takes the box's link only when
    the box prints exactly one."""
    anchors = [a for a in box.select(_ART_BUY_SEL) if a.get("href")]
    strongs = box.select("h4 strong")
    if len(slots) == 1:
        if len(anchors) == 1 and all(_ART_SLOT.match(st.get_text(" ", strip=True)) for st in strongs):
            return {slots[0][0]: anchors[0]["href"]}
        return {}
    pairs, cur = [], None
    for el in box.select("h4 strong, h4 " + _ART_BUY_SEL.replace(", ", ", h4 ")):
        if el.name == "strong":
            m = _ART_SLOT.match(el.get_text(" ", strip=True))
            if not m:
                return {}
            cur = [f"{int(m.group(1)):02d}:{m.group(2)}", []]
            pairs.append(cur)
        elif el.get("href"):
            if cur is None:
                return {}
            cur[1].append(el["href"])
    times = [t for t, _ in pairs]
    if (len(pairs) != len(slots) or len(set(times)) != len(times) or set(times) != {t for t, _ in slots}
            or any(len(ls) != 1 for _, ls in pairs) or len(anchors) != len(pairs)):
        return {}
    return {t: ls[0] for t, ls in pairs}


def art_day_verdict(soup, date):
    """Does a theatre.art.bg day page really list `date`? For a date it has no
    programme for, the site answers with TODAY's listings in another template
    (`.postanovka` blocks, no schema.org Events) while its breadcrumb still
    echoes the requested date — which is how today's five shows were filed under
    14 Dec 2026. Every genuine listing carries its own schema.org Event whose
    startDate is the day. Returns "ok" (one Event per listing, every startDate is
    `date`), "other" (the page lists another day: Events dated otherwise, or the
    fallback template without Events) or "unknown" (cannot tell)."""
    boxes = soup.select(".afishbox")
    dates = [m.group(1) for sc in soup.select('script[type="application/ld+json"]')
             for m in [_ART_EVENT_DATE.search(sc.string or sc.get_text() or "")] if m]
    if boxes and dates and len(dates) == len(boxes) and set(dates) == {date}:
        return "ok"
    if (dates and date not in dates) or (not dates and soup.select(".postanovka")):
        return "other"
    return "unknown"


def scrape_theatre_day(date, session):
    """One day of the Sofia aggregator. Each `.afishbox` carries a clean title
    (its own <h3><a>), every performance time with its stage (see art_slots),
    the venue's theatre id (from the kupi-bilet link, so a row can be attributed
    to a specific venue) and that buy link. Returns (title, date, time,
    theatre_id, buy_link, hall, event_page, price, slot_link) — one row per
    performance; event_page is the production's own theatre.art.bg page, price the
    text the listing prints ("от 6.00 до 7.00 €"), slot_link the kupi-bilet link
    printed for that very performance (art_slot_links; the PLINKS source), while
    buy_link is the listing's first one (its theatre id); any of the last six is
    None when a listing lacks it. None when the page did not arrive or its day cannot be
    verified (art_day_verdict); [] when the site shows another day's listings
    for this date, i.e. it publishes nothing for it."""
    soup = fetch(THEATRE_DAY_URL.format(date=date), session)
    if soup is None:
        return None
    verdict = art_day_verdict(soup, date)
    if verdict == "other":
        # the site has no programme for this date and showed another day's:
        # it lists nothing for `date` (never file those rows under it)
        return []
    if verdict != "ok" or not page_echoes_date(soup, date):
        return None                     # cannot verify the day: keep-previous decides
    out = []
    boxes = soup.select(".afishbox")
    if boxes:
        for box in boxes:
            h = box.select_one("h3 a, h3")
            title = (h.get("title") or h.get_text(" ", strip=True)).strip() if h else ""
            if not title or not (2 < len(title) < 160):
                continue
            buy = box.select_one(_ART_BUY_SEL)
            tid, link = None, None
            if buy and buy.get("href"):
                link = buy["href"]
                if link.startswith("/"):
                    link = ART_BASE + link
                m = _ART_TID.search(buy["href"])
                tid = m.group(1) if m else None
            if tid is None:
                vlink = box.select_one("h5 a[href]")
                if vlink:
                    m = _ART_SLUG_TID.search(vlink.get("href") or "")
                    tid = m.group(1) if m else None
            pa = box.select_one("h3 a[href]")
            page = pa.get("href") if pa is not None else None
            page = (ART_BASE + page) if page and page.startswith("/") else (page or None)
            pnode = box.select_one("a.kupi_bilet h6 span, h6 span")
            price = re.sub(r"\s+", " ", pnode.get_text(" ", strip=True)).strip() if pnode else None
            slots = art_slots(box)
            own = art_slot_links(box, slots)
            for time_, hall in slots:
                sl = own.get(time_)
                if sl and sl.startswith("/"):
                    sl = ART_BASE + sl
                out.append((title, date, time_, tid, link, hall, page, price or None, sl))
    return out


def scrape_theatre_page(url, session, window):
    """Scan a venue's monthly/season programme page once. Yields (title, date,
    time) only for rows carrying BOTH a date inside the window and a single
    time. Best-effort and title-matched downstream, so a page whose markup we
    can't parse simply contributes nothing — it never removes existing data."""
    soup = fetch(url, session)
    if soup is None:
        return []
    year0 = window[0][:4]
    out = []
    for row in soup.select("li, tr, article, .event, .performance, .show, .programa-item, .program-item"):
        text = row.get_text(" ", strip=True)
        if not text or len(text) > 400:
            continue
        times = [f"{int(h):02d}:{m}" for h, m in TIME_RE.findall(text)]
        if len(times) != 1:
            continue
        # Bulgarian venues write "18 септември" at least as often as "18.09".
        date = find_date(text, window, default_year=year0)
        if not date or date not in window:
            continue
        title = TIME_RE.sub("", BG_DATE_SUB.sub("", DATE_RE.sub("", text))).strip(" ·,-–—|")
        title = re.sub(r"\s{2,}", " ", title)
        if 2 < len(title) < 160:
            out.append((title, date, times[0]))
    return out


# --- dedicated venue parsers (own sites, venue known) ----------------------
# Each returns (title, date, time, venue_id, buy_link). The venue is fixed, so an
# uncatalogued title is minted and attributed correctly downstream. Only clean,
# per-item markup is read (title, date and time each from their own element), so
# nothing is ever reconstructed by splitting concatenated text.

def _abs(base, href):
    if not href:
        return None
    if href.startswith("http"):
        return href
    return base.rstrip("/") + "/" + href.lstrip("/")


def scrape_th199(session, window):
    """Театър 199 — theatre199.org/bg/schedule. Each `.js-card` holds a `.date`
    (DD.MM), a `.list-time` (HH:MM), a title in `article h4 a`, and that anchor's
    href as the per-play deep link. The year is inferred from the window."""
    soup = fetch(THEATRE_OWN_SOURCES["th199"], session)
    if soup is None:
        return []
    year0 = int(window[0][:4])
    winset = set(window)
    out = []
    for card in soup.select(".js-card, .news-resum-card"):
        dnode = card.select_one(".datе-label .date, .date")
        tnode = card.select_one(".list-time")
        tnode_a = card.select_one("article.resume-text h4 a, .resume-text h4 a, h4 a")
        if not (dnode and tnode and tnode_a):
            continue
        dm = re.search(r"\b(\d{1,2})[.\-/](\d{1,2})\b", dnode.get_text(" ", strip=True))
        tm = TIME_RE.search(tnode.get_text(" ", strip=True))
        if not dm or not tm:
            continue
        d, mo = int(dm.group(1)), int(dm.group(2))
        # the schedule is forward-looking; pick the year that lands it in window.
        date = None
        for y in (year0, year0 + 1):
            try:
                cand = dt.date(y, mo, d).isoformat()
            except ValueError:
                continue
            if cand in winset:
                date = cand
                break
        if not date:
            continue
        title = tnode_a.get_text(" ", strip=True)
        if not (2 < len(title) < 160):
            continue
        out.append((title, date, f"{int(tm.group(1)):02d}:{tm.group(2)}",
                    "th199", _abs("https://theatre199.org", tnode_a.get("href"))))
    return out


# Топлоцентрала writes times as "19.00часа" and the title with a trailing
# "Режисьор: …" / "ПРЕМИЕРА" tail that must be dropped so the card shows the play,
# not the credits.
_TOPLO_TAIL = re.compile(r"\s*(Режисьор|Хореограф|Автор|ПРЕМИЕРА|I ПРЕМИЕРА)\b.*$", re.I)


def scrape_toplo(session, window):
    """Топлоцентрала — toplocentrala.bg. Each `.program-list-item` has a
    `.program-date` (long-form Bulgarian), `.program-time` ("19.00часа") and a
    `.program-title`; the item's own anchor is the deep link."""
    soup = fetch(THEATRE_OWN_SOURCES["toplo"], session)
    if soup is None:
        return []
    year0 = window[0][:4]
    out = []
    for it in soup.select(".program-list-item"):
        dnode = it.select_one(".program-date")
        tnode = it.select_one(".program-time")
        titlenode = it.select_one(".program-title > div") or it.select_one(".program-title")
        if not (dnode and tnode and titlenode):
            continue
        date = find_date(dnode.get_text(" ", strip=True), window, default_year=year0)
        tm = re.search(r"\b([01]?\d|2[0-3])[.:]([0-5]\d)\b", tnode.get_text(" ", strip=True))
        if not date or date not in window or not tm:
            continue
        title = _TOPLO_TAIL.sub("", titlenode.get_text(" ", strip=True)).strip(" ·,-–—|")
        title = re.sub(r"\s{2,}", " ", title)
        if not (2 < len(title) < 160):
            continue
        link = it.select_one("a[href]")
        out.append((title, date, f"{int(tm.group(1)):02d}:{tm.group(2)}",
                    "toplo", _abs("https://toplocentrala.bg", link.get("href") if link else None)))
    return out


# Зад канала (Drupal) renders dates as "7 Окт. 2026 - 19:00" with abbreviated,
# dotted month names the full-name BG_MONTHS table does not cover.
_ZK_MON = {"ян": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "юни": 6, "юли": 7,
           "авг": 8, "сеп": 9, "окт": 10, "ное": 11, "дек": 12}


def scrape_zadkanala(session, window):
    """Зад канала — zadkanala.bg/programa, a Drupal views table. Each `<tr>` has a
    `.date-display-single` whose `content` attribute is an ISO datetime (date and
    time together) and a `.views-field-title` anchor (title + an own-site detail
    link). The "buy" link points at a WordPress login, so the detail page is used
    as the deep link instead."""
    soup = fetch(THEATRE_OWN_SOURCES["zad-kanala"], session)
    if soup is None:
        return []
    winset = set(window)
    out = []
    for span in soup.select(".date-display-single"):
        row = span.find_parent("tr") or span.parent
        titlenode = (row.select_one(".views-field-title a")
                     or row.select_one(".views-field-title")) if row else None
        if not titlenode:
            continue
        iso = span.get("content") or ""
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})", iso)
        if m:
            date = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
            time_ = f"{m.group(4)}:{m.group(5)}"
        else:  # fall back to the rendered "D Мес. YYYY - HH:MM" text
            dtext = span.get_text(" ", strip=True)
            dm = re.search(r"\b(\d{1,2})\s+([А-Яа-я]{3})[.а-я]*\s+(\d{4})", dtext)
            tm = TIME_RE.search(dtext)
            mon = _ZK_MON.get(dm.group(2).lower()[:3]) if dm else None
            if not dm or not tm or not mon:
                continue
            try:
                date = dt.date(int(dm.group(3)), mon, int(dm.group(1))).isoformat()
            except ValueError:
                continue
            time_ = f"{int(tm.group(1)):02d}:{tm.group(2)}"
        if date not in winset:
            continue
        title = re.sub(r"\s{2,}", " ", titlenode.get_text(" ", strip=True)).strip(" ·,-–—|")
        if not (2 < len(title) < 160):
            continue
        href = titlenode.get("href") if titlenode.name == "a" else None
        out.append((title, date, time_, "zad-kanala",
                    _abs("https://zadkanala.bg", href)))
    return out


ARTVENT_BASE = "https://artvent.bg"
ARTVENT_DATE = re.compile(r"\b(\d{1,2})-(\d{1,2})-(\d{4})\b")


def scrape_artvent(session, window, artvent_ids):
    """Artvent stages its own productions. The /programa index links to each
    /event/<slug> page, which lists exact date+time pairs in .ticket.item rows
    (e.g. "29-09-2026 19:00"). We match a slug to a catalogued Artvent show id
    (id == slug) and return (show_id, date, time, detail_url). Titles/dates are
    never invented: only slugs already present as SHOWS are harvested."""
    idx = fetch(ARTVENT_URL, session)
    if idx is None:
        return []
    winset, out, seen = set(window), [], set()
    slugs = []
    for a in idx.select("a[href*='/event/']"):
        m = re.search(r"/event/([^/?#]+)", a.get("href") or "")
        if m:
            slugs.append(m.group(1))
    emitted = set()
    for slug in slugs:
        if slug in seen:
            continue
        seen.add(slug)
        if slug not in artvent_ids:
            continue                       # not catalogued — never invent a show
        ev = fetch(f"{ARTVENT_BASE}/event/{slug}", session)
        if ev is None:
            continue
        link = f"{ARTVENT_BASE}/event/{slug}"
        for item in ev.select(".ticket.item, .event-meta"):
            tx = item.get_text(" ", strip=True)
            dm, tm = ARTVENT_DATE.search(tx), TIME_RE.search(tx)
            if not dm or not tm:
                continue
            d, mo, y = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
            try:
                dstr = dt.date(y, mo, d).isoformat()
            except ValueError:
                continue
            if dstr not in winset:
                continue
            time_ = f"{int(tm.group(1)):02d}:{tm.group(2)}"
            k = (slug, dstr, time_)
            if k in emitted:
                continue
            emitted.add(k)
            out.append((slug, dstr, time_, link))
    return out


def norm(s):
    s = s.lower().replace("ё", "е")
    s = re.sub(r"[„“”\"'’«»\.\,\!\?\:\;\-–—\(\)\[\]]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# --- minimal arthouse-film synthesis ---------------------------------------
# Independent cinemas (Одеон, Г8, Дом на киното, Влайкова, Люмиер) overwhelmingly
# screen films the hand-curated FILMS catalogue never listed. The old scraper
# dropped any unmatched title, which is why those halls showed almost nothing.
# Instead we mint a MINIMAL, source-faithful film record (title + a placeholder
# gradient; no invented year/runtime/synopsis) and persist it in cinema_films.json
# (keep-previous), which inject_films.py merges into FILMS before the build gate.
_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh",
    "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n",
    "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
    "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sht", "ъ": "a", "ь": "y",
    "ю": "yu", "я": "ya",
}


def slugify(title):
    """Stable, URL-safe id from a (usually Bulgarian) title. The id is cosmetic —
    never shown to the user — so transliteration need only be deterministic."""
    s = (title or "").lower().replace("ё", "е")
    s = "".join(_TRANSLIT.get(ch, ch) for ch in s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    return s[:60]


# Every minted id is a lower-case ASCII slug: the browser refuses a poster path with
# any other letter (safeImg), so a look-alike Cyrillic letter in an id silently cost
# a play its poster (skaperniкat, 2026-10-22). verify_build.py checks the same rule.
SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]*")


def safe_base(base, prefix, title):
    """`base` when it is a valid slug, else a stable hashed one (prefix-<md5>)."""
    import hashlib
    if base and SLUG_RE.fullmatch(base):
        return base
    return prefix + "-" + hashlib.md5(norm(title).encode()).hexdigest()[:8]


# Dark two-colour gradients; genPoster() draws light shapes over g[0]->g[1]. Chosen
# by hashing the id so each synthesised film gets a stable, distinct placeholder.
_GRADS = [
    ["#241B33", "#45275F"], ["#1B2733", "#27485F"], ["#331B24", "#5F2745"],
    ["#1B331F", "#275F3A"], ["#332A1B", "#5F4527"], ["#2A331B", "#4A5F27"],
    ["#1B3330", "#275F57"], ["#2B1B33", "#50275F"], ["#331B1B", "#5F2727"],
]


def grad_for(fid):
    import hashlib
    return _GRADS[int(hashlib.md5(fid.encode("utf-8")).hexdigest(), 16) % len(_GRADS)]



# --- cinemas: official programmes first, the aggregator only where they are silent
# Owner's rule: listings must be valid and accurate at all times. Each venue's
# OWN programme (official_sources.py) is authoritative for every date it has
# published; programata rows inside that range are discarded (each disagreement
# logged); programata rows after it are kept as PRELIMINARY — PRELIM_FROM marks
# the first such date per venue for the UI. A venue whose official source is
# unreachable keeps last run's rows and PRELIM_FROM. (Cineland's own programme
# is read from its site's API since 2026-10-24; before that all of its
# aggregator rows were preliminary.)

# programata pages per venue: the aggregator, used only where the venue is silent.
AGGREGATOR_VENUES = ("cc-sofia", "cc-paradise", "arena-mega", "arena-mall", "arena-serdika", "cg-ring",
                     "cg-park", "cineland", "odeon", "g8", "dom-kino")
# Order in which official titles are resolved and minted: proper-case sources
# before Cine Grand's ALL-CAPS titles, so a minted card reads "Паяци", not "ПАЯЦИ".
# arena-serdika (Кино Арена DELUXE Сердика Център): its own programme (kinoarena.com)
# first, programata's opening-article page as the fallback, like Mega and The Mall.
CINEMA_ORDER = ("cc-sofia", "cc-paradise", "arena-mega", "arena-mall", "arena-serdika", "odeon", "g8",
                "dom-kino", "vlaikova", "lumiere", "cg-ring", "cg-park", "cineland")


def _host(url):
    from urllib.parse import urlparse
    h = (urlparse(url or "").hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def allowed_vlink(venue, url):
    allowed = VENUE_LINK_ALLOWLIST.get(venue, [])
    h = _host(url)
    return bool(url and allowed and "programata.bg" not in h and any(a in h for a in allowed))


def venue_vlink(venue, url):
    """A VLINKS url as it must be stored for that venue: a Cine Grand film page
    carries the venue's own cinema_slug (otherwise cinegrand.bg shows Парк
    Център's screenings for a Ring Mall row). Other urls are unchanged."""
    if venue in OS.CG_CINEMAS:
        return OS.cinegrand_film_url(url, venue)
    return url


def _day_after(iso):
    return (dt.date.fromisoformat(iso) + dt.timedelta(days=1)).isoformat()


def _day_before(iso):
    return (dt.date.fromisoformat(iso) - dt.timedelta(days=1)).isoformat()


def identity_meta(meta):
    """The parts of a source's metadata that identify a film."""
    meta = meta or {}
    out = {}
    for k in ("year", "runtime", "original_title"):
        if meta.get(k):
            out[k] = meta[k]
    if not out.get("year") and meta.get("alt_title"):
        out["year"] = FI.title_year(meta["alt_title"])
    return out


def choose_display(titles):
    """The variant to print on a minted card: one a person typed in normal case
    beats an ALL-CAPS one; then the most frequent; then the first seen."""
    from collections import Counter
    c = Counter(titles)
    best = sorted(c, key=lambda t: (t.upper() == t, -c[t], titles.index(t)))[0]
    return FI.clean_title(best, keep_prefix=True) or best


def held_title(index, title, venue, slots):
    """A title held back because it fits two or more films and nothing decides
    between them (FilmIndex.resolve(title, venue) answered "ambiguous" just now):
    what health.json needs to ask a human (ambiguous_flags). slots: its
    screenings, (venue, date, time) each — shown under no film meanwhile."""
    return {"title": title, "venue": venue,
            "candidates": list(index.ambiguous.get((title, venue)) or ()),
            "slots": sorted({tuple(s) for s in slots})}


def ambiguous_flags(held, index=None):
    """health.json warnings, one per title held back because it fits two or more
    films and nothing decides between them: the title, where it is listed, the
    candidate film ids (with their years, when `index` knows them) and the alias
    line that would place it. A person decides; the pipeline never picks one, and
    nothing here writes scripts/film_aliases.json. held: held_title() entries of
    the venues' own programmes, the festivals and the aggregator — the spellings
    and venues of one title (the same key, the same candidates) share a warning."""
    groups = {}
    for h in held or ():
        cands = tuple(h.get("candidates") or ())
        g = groups.setdefault((FI.key(h["title"]), cands), {"titles": [], "venues": set(), "slots": set()})
        if h["title"] not in g["titles"]:
            g["titles"].append(h["title"])
        g["venues"].add(h["venue"])
        g["slots"].update(tuple(s) for s in h.get("slots") or ())
    out = []
    for (_k, cands), g in sorted(groups.items()):
        venues = sorted(g["venues"] | {s[0] for s in g["slots"]})

        def named(fid):
            y = index.film_year(fid) if index is not None and fid in index.films else None
            return f"{fid} ({y})" if y else fid

        alias = json.dumps({"titles": g["titles"], "film": "ONE OF: " + " | ".join(cands),
                            "venues": venues, "reason": "…"}, ensure_ascii=False)
        out.append({"level": "warning", "venue": ", ".join(venues),
                    "message": (" / ".join(f"„{t}“" for t in g["titles"])
                                + f" fits {len(cands)} films and nothing decides between them: "
                                + ", ".join(named(c) for c in cands)
                                + f". Its {len(g['slots'])} screening(s) are held back (shown under no film) "
                                  "until a person decides: add to \"groups\" in scripts/film_aliases.json "
                                + alias)})
    return out


def resolve_official_rows(index, results, agg_strict, mint):
    """Map every official row to a film id, minting a film for a title no rule
    can place. results: {venue: OfficialResult}; agg_strict: {(venue, date,
    time): {fid}} from the aggregator (corroborates subtitle variants); mint:
    callable(display_title, venue, meta) -> fid. A title that fits two or more
    films with nothing to decide between them (FilmIndex.resolve: "ambiguous")
    is neither placed nor minted: its rows are left out, and it is returned for
    a human to decide. Returns ({venue: [(fid, date, time, meta, title)]},
    [minted fid], [held title (held_title)])."""
    from collections import defaultdict
    slots, metas = defaultdict(list), {}
    for v, res in results.items():
        for title, d, t, meta in res.rows:
            slots[(title, v)].append((d, t))
            m = metas.setdefault((title, v), dict(meta or {}))
            for k_, val in (meta or {}).items():
                m.setdefault(k_, val)
    order = sorted(slots, key=lambda tv: (CINEMA_ORDER.index(tv[1]) if tv[1] in CINEMA_ORDER else 99, tv[0]))

    def corroborator(tv):
        v, sl = tv[1], slots[tv]
        return lambda fid: any(fid in agg_strict.get((v, d, t), ()) for d, t in sl)

    resolved, pending, held = {}, [], {}
    for tv in order:
        fid, rule = index.resolve(tv[0], tv[1], identity_meta(metas[tv]), corroborator(tv))
        if fid:
            resolved[tv] = fid
        elif rule == "ambiguous":                     # two films fit: never guessed, never minted
            held[tv] = held_title(index, tv[0], tv[1], [(tv[1], d, t) for d, t in slots[tv]])
        else:
            pending.append(tv)
    minted = []
    while pending:
        groups = defaultdict(list)
        for tv in pending:
            groups[FI.key(tv[0])].append(tv)
        k = max(groups, key=lambda g: (sum(len(slots[m]) for m in groups[g]), g))
        members = groups[k]
        meta = {}
        for m in members:
            for k_, val in metas[m].items():
                if val not in (None, "", []):
                    meta.setdefault(k_, val)
        fid = mint(choose_display([m[0] for m in members]), members[0][1], meta)
        minted.append(fid)
        for m in members:
            resolved[m] = fid
        still = []
        for tv in pending:
            if tv in members:
                continue
            fid2, rule2 = index.resolve(tv[0], tv[1], identity_meta(metas[tv]), corroborator(tv))
            if fid2:
                resolved[tv] = fid2
            elif rule2 == "ambiguous":                # the film just minted made it a tie
                held[tv] = held_title(index, tv[0], tv[1], [(tv[1], d, t) for d, t in slots[tv]])
            else:
                still.append(tv)
        pending = still
    out = defaultdict(list)
    for v, res in results.items():
        for title, d, t, meta in res.rows:
            if (title, v) in held:
                continue                              # shown under no film until a human decides
            out[v].append((resolved[(title, v)], d, t, meta or {}, title))
    return dict(out), minted, [held[tv] for tv in order if tv in held]


def place_kept(index, venue, title, slots, link, independent, mint, held=None):
    """The film of an aggregator row that survives a venue's merge and that no
    strict rule placed (merge_cinema_venue's resolve_kept): the identity rules;
    else, at an independent cinema (`independent`: their ids) and with a link, a
    film minted for it — an arthouse title only the aggregator lists, after the
    venue's own programme ends (preliminary rows only). A title that fits two or
    more films with nothing to decide between them (FilmIndex: "ambiguous") gets
    None: never one of them, never a minted film; `held` ({(title, venue):
    held_title}) notes it with its `slots` [(venue, date, time)] for health.json."""
    fid, rule = index.resolve(title, venue)
    if rule == "ambiguous":
        if held is not None:
            h = held.setdefault((title, venue), held_title(index, title, venue, ()))
            h["slots"] = sorted(set(h["slots"]) | {tuple(s) for s in slots})
        return None
    if not fid and venue in independent and link:
        fid = mint(FI.clean_title(title, keep_prefix=True) or title, venue)
    return fid


def merge_cinema_venue(venue, status, official_rows, coverage, agg_rows, agg_fetched,
                       prev_rows, prev_prelim, floor, end, resolve_kept=None,
                       confirmed_to=None, expired=False):
    """One venue's SHOWTIMES rows and PRELIM_FROM date. Pure — no network.

    status        "official"    coverage=(from, to); official_rows=[(fid, date, time)]
                  "unreachable" the official source failed (or failed its
                                self-check) this run: every row is PRELIMINARY
                                from today (owner, 2026-10-09). Every previous row
                                is kept — the aggregator never deletes one — and
                                the aggregator only ADDS rows on dates the kept
                                rows do not cover: neither a date with a kept row
                                nor one up to confirmed_to (the last date the
                                venue's own programme vouched for when last read).
                                The same film on a kept date at another time is
                                logged (info["conflicts"]), the kept row stays.
                                Once the source has failed for more than
                                venue_state.KEEP_DAYS days (expired) nothing is
                                kept: the aggregator's rows alone.
                  "none"        no official source exists: aggregator rows, all
                                preliminary from today (keep-previous if the
                                aggregator is down too, until expired)
    agg_rows      [(fid or None, title, date, [times], link)] — fid resolved
                  strictly; resolve_kept(title, date, times, link) may place
                  (or mint) an unresolved row that survives the merge.
    prev_rows     last run's SHOWTIMES rows for this venue.
    Returns (rows, prelim_from, info). Rows are never dated before `floor`.
    """
    from collections import defaultdict
    info = {"status": status, "discarded": [], "added": 0, "prelim_rows": 0, "unplaced": []}
    cells = defaultdict(set)

    def put(fid, d, times):
        if fid and floor <= d <= end:
            cells[(fid, d)].update(times)

    def finish(prelim):
        rows = [[fid, venue, d, sorted(ts)] for (fid, d), ts in cells.items() if ts]
        rows.sort(key=lambda r: (r[2], r[0]))
        return rows, prelim, info

    def place(fid, title, d, times, link):
        if not fid and resolve_kept:
            fid = resolve_kept(title, d, times, link)
        if not fid:
            info["unplaced"].append([d, title, list(times)])
        return fid

    if status == "unreachable":
        conf = None if expired else (confirmed_to or (_day_before(prev_prelim) if prev_prelim else None))
        info["kept"], info["conflicts"] = 0, []
        held = defaultdict(set)                       # date -> film ids kept on it
        if not expired:
            for r in prev_rows:
                if floor <= r[2] <= end and r[3]:
                    put(r[0], r[2], r[3])
                    info["kept"] += len(r[3])
                    held[r[2]].add(r[0])
        if agg_fetched:
            for fid, title, d, times, link in agg_rows:
                if not (floor <= d <= end):
                    continue
                if not expired and (d in held or (conf and d <= conf)):
                    other = sorted(set(times) - cells.get((fid, d), set())) if fid in held.get(d, ()) else []
                    if other:                         # same film, same day, another time: kept row wins
                        info["conflicts"].append([d, fid, sorted(cells[(fid, d)]), other])
                    continue
                fid = place(fid, title, d, times, link)
                put(fid, d, times)
        info["prelim_rows"] = sum(len(ts) for ts in cells.values())
        return finish(floor)

    if status == "none":
        if agg_fetched:
            for fid, title, d, times, link in agg_rows:
                if floor <= d <= end:
                    fid = place(fid, title, d, times, link)
                    put(fid, d, times)
                    info["prelim_rows"] += len(times) if fid else 0
        elif not expired:
            for r in prev_rows:
                put(r[0], r[2], r[3])
        return finish(floor)

    cf, ct = max(coverage[0], floor), min(coverage[1], end)
    official = defaultdict(set)                       # date -> {(fid, time)}
    extras = defaultdict(set)                         # (fid, date) -> times, after coverage
    for fid, d, t in official_rows:
        if cf <= d <= ct:
            official[d].add((fid, t))
            put(fid, d, [t])
        elif ct < d <= end:
            extras[(fid, d)].add(t)
    agg_dates = set()
    agg_seen = defaultdict(set)
    for fid, title, d, times, link in agg_rows:
        if not (cf <= d <= ct):
            continue
        agg_dates.add(d)
        for t in times:
            agg_seen[d].add((fid, t))
            if fid is None or (fid, t) not in official[d]:
                info["discarded"].append([d, t, title, fid])
    info["added"] = sum(1 for d in agg_dates for x in official[d] if x not in agg_seen[d])
    if agg_fetched:
        for fid, title, d, times, link in agg_rows:
            if ct < d <= end:
                fid = place(fid, title, d, times, link)
                if fid and (fid, d) not in extras:    # the venue's own row wins that film/day
                    put(fid, d, times)
                    info["prelim_rows"] += len(times)
    else:
        for r in prev_rows:
            if ct < r[2] <= end and (r[0], r[2]) not in extras:
                put(r[0], r[2], r[3])
                info["prelim_rows"] += len(r[3])
    for (fid, d), ts in extras.items():
        put(fid, d, ts)
        info["prelim_rows"] += len(ts)
    if cf > floor and prev_prelim:
        # the venue's published range starts after today: keep only what the
        # previous run had confirmed for those days, never aggregator rows.
        for r in prev_rows:
            if floor <= r[2] < cf and r[2] < prev_prelim:
                put(r[0], r[2], r[3])
    return finish(_day_after(ct))


# --- festivals: their programmes as official sources (wave F3) ----------------
# official_festivals.py reads CineLibri and Kinomania. Their screenings join the
# cinema rows by merge_festival_rows(); their titles are resolved (or minted) by
# resolve_festival_films(); details and posters fill film_info.json only where the
# app has nothing (festival_details()).

def allowed_festival_link(venue, url):
    """A festival row's ticket link: the venue's own ticketing, or a festival's
    site / ticket shop (official_festivals.TICKET_HOSTS)."""
    h = _host(url)
    return bool(url and url.startswith("https://") and "programata.bg" not in h
                and (allowed_vlink(venue, url) or any(h == t or h.endswith("." + t) for t in OF.TICKET_HOSTS)))


def titles_related(title, rec):
    """True when a festival title and a film record's title differ only by added
    whole words: 'Ембарго' / 'СИНЕЛИБРИ 2026 – ЕМБАРГО | представяне на
    творчеството на Жозе Сарамаго' (Влайкова's spelling), or by script."""
    ka = FI.key(title)
    if not ka:
        return False
    for t in (rec.get("bg"), rec.get("en"), rec.get("originalTitle")):
        kb = FI.key(t or "")
        if kb and (kb == ka or kb.startswith(ka + " ") or ka.startswith(kb + " ")
                   or FI.translit(kb) == FI.translit(ka)):
            return True
    return False


def resolve_festival_films(index, films, slots, own_slots, mint, festival):
    """Map each festival film shown at an app venue to a film id.

    films      {title: festival film record (official_festivals)}
    slots      {title: [(venue, date, time)]} — its screenings at app venues
    own_slots  {(venue, date, time): {film id}} — what the venues' own programmes
               list in that slot
    mint       callable(title, venue, meta) -> new film id
    Rules, in order: FilmIndex (alias, exact, original title, translit; a subtitle
    variant when a venue's own programme has the same venue/date/time under it;
    a one-letter spelling variant); then SLOT — a venue's own programme lists
    exactly one film in one of the festival's slots and the two titles differ only
    by added words; else a film is minted from the festival page. A merge is never
    forced: a wrong merge is worse than a second card. A title that fits two or
    more films with nothing to decide between them (FilmIndex: "ambiguous") gets
    no film at all — no SLOT rule, no minting: it is left out of the map, and its
    decision (film None, rule "ambiguous") carries the held title (held_title) for
    health.json. Returns ({title: fid}, decisions), a decision being {festival,
    title, film, rule, detail, unsure}; every rule but an exact match or a curated
    alias, and a match whose runtime is more than 10 minutes off, is marked unsure
    for the run report."""
    out, decisions = {}, []
    for title in sorted(slots, key=lambda t: (-len(slots[t]), t)):
        f = films.get(title) or {}
        meta = {k: v for k, v in (("year", f.get("year")), ("runtime", f.get("runtime")),
                                  ("original_title", f.get("original"))) if v}
        sl = slots[title]
        n_log = len(index.log)
        fid, rule = index.resolve(title, sl[0][0], meta,
                                  lambda c, sl=sl: any(c in own_slots.get(s, ()) for s in sl))
        detail = index.log[-1]["detail"] if len(index.log) > n_log else ""
        if rule == "ambiguous":                       # two films fit: never guessed, never minted
            decisions.append({"festival": festival, "title": title, "film": None, "rule": rule,
                              "detail": detail, "unsure": False,
                              "held": held_title(index, title, sl[0][0], sl)})
            continue
        unsure = bool(fid) and rule not in ("exact", "alias")   # an alias is a human's decision
        if fid:
            fr, rr = index.film_runtime(fid), _pos_int(f.get("runtime"))
            if fr and rr and abs(fr - rr) > 10:
                unsure, detail = True, (detail + "; " if detail else "") + f"runtime {rr} vs {fr} min"
        else:
            cands = set()
            for s in sl:
                cands |= set(own_slots.get(s, ()))
            near = sorted(c for c in cands if c in index.films
                          and titles_related(title, index.films[c])
                          and not index._veto(c, _pos_int(f.get("year")), _pos_int(f.get("runtime")), 20))
            if len(near) == 1:
                fid, rule, unsure = near[0], "slot", True
                detail = (f"{title!r} ~ {index.films[fid].get('bg')!r}: the venue's own programme "
                          f"lists it at the festival's time")
            elif len(near) > 1:
                detail = f"several films in the festival's slot ({', '.join(near)}) — not merged"
        if not fid:
            m = dict(meta)
            if f.get("genres_text"):
                m["genres_text"] = [f["genres_text"]]
            for k in ("country", "url"):
                if f.get(k):
                    m[k] = f[k]
            fid, rule = mint(title, sl[0][0], m), "minted"
        out[title] = fid
        decisions.append({"festival": festival, "title": title, "film": fid, "rule": rule,
                          "detail": detail, "unsure": unsure})
    return out, decisions


def merge_festival_rows(rows, prelim_from, own, fest_rows, fest_cover, prev_fest_rows,
                        prev_prelim_rows, floor, end, festival_venues=FESTIVAL_VENUES,
                        kept_venues=()):
    """Festival screenings into the cinema rows. Pure — no network.

    rows             SHOWTIMES after the cinema merge: [[fid, venue, date, [times]]]
    prelim_from      {venue: first preliminary date} after the cinema merge
    own              {venue: {(fid, date): {times}}} — what the venue's OWN programme
                     lists: this run's official rows on every date (advance sales
                     included); for a venue whose source failed, the kept rows dated
                     before its PRELIM_FROM. Empty for a venue whose programme the
                     app does not read (Casa Libri).
    fest_rows        {festival: [(fid, venue, date, time)]} — each festival's
                     screenings at app venues this run (last run's, for a festival
                     that could not be read: keep-previous)
    fest_cover       {festival: (from, to)} — the festival days those rows cover
    prev_fest_rows   {festival: [(fid, venue, date, time)]} — what each festival
                     listed last run. Those times leave the rows first, so a
                     screening the festival dropped goes, but never a time the
                     venue's own programme lists. A festival absent from fest_rows
                     (no data at all this run) keeps last run's rows untouched.
    prev_prelim_rows last run's PRELIM_ROWS: [(fid, venue, date)]
    kept_venues      cinemas whose own programme could not be read this run
                     (venue_state: every previous row kept, preliminary from
                     today). Their kept rows are not their programme — no festival
                     row is "listed" or "contradicted" by them (`own` has nothing
                     for them) — and none of them is removed here; the festival's
                     rows are added, preliminary by date.
    Returns (rows, prelim_from, prelim_rows, info).

    The rules (owner, 2026-10-09):
      venue with its own programme (every cinema but FESTIVAL_VENUES)
        * the venue lists the film that day at that time: nothing to add;
        * it lists the film that day at other times only: the venue wins — the
          festival row is dropped and logged in info["contradicted"];
        * it does not list the film that day, on a date its programme covers
          (before PRELIM_FROM): added, and [film, venue, date] goes into
          PRELIM_ROWS — preliminary per row;
        * the date is after its coverage: added, preliminary by date (PRELIM_FROM;
          a venue with none — Casa Libri — gets PRELIM_FROM = today).
      venue without a programme of its own (FESTIVAL_VENUES)
        * added, confirmed. On a day a festival covers, its rows are exactly the
          festivals' (last run's rows that day are replaced); its PRELIM_FROM is
          the day after the last festival day covered.
    A row marked preliminary per row last run stays marked while it stands and
    the venue still does not list the film that day: a kept row never turns
    confirmed. info["clash"] lists festival rows added where the venue's own
    programme has ANOTHER film at that very venue, date and time — a likely
    identity miss (a second card for one screening), for a human to judge."""
    from collections import defaultdict
    info = {k: [] for k in ("confirmed", "prelim_row", "prelim_date", "listed", "contradicted", "clash")}
    slot_films = defaultdict(set)
    for v, o in own.items():
        for (fid, d), ts in o.items():
            for t in ts:
                slot_films[(v, d, t)].add(fid)
    cells = defaultdict(set)
    for r in rows:
        cells[(r[0], r[1], r[2])].update(r[3])
    pf = dict(prelim_from)

    def own_times(fid, v, d):
        return own.get(v, {}).get((fid, d)) or set()

    # 1. last run's festival rows leave first (for a festival with data this run)
    now_at = defaultdict(set)                     # this run: (festival, fid, date, time) -> venues
    for fest, rs in fest_rows.items():
        for fid, v, d, t in rs:
            now_at[(fest, fid, d, t)].add(v)
    for fest, prev in (prev_fest_rows or {}).items():
        if fest not in fest_rows:
            continue
        for fid, v, d, t in prev:
            if v in kept_venues and not (now_at.get((fest, fid, d, t), set()) - {v}):
                continue                          # a kept venue keeps every previous row, except
                # one the festival now files at another venue (a venue told apart, Euro Cinema
                # from G8, 2026-10-29): that screening moves, it is not doubled
            if t not in own_times(fid, v, d) and (fid, v, d) in cells:
                cells[(fid, v, d)].discard(t)
    spans = [tuple(c) for c in fest_cover.values() if c and c[0] and c[1]]
    for k in list(cells):
        if k[1] in festival_venues and any(a <= k[2] <= b for a, b in spans):
            del cells[k]
    # 2. this run's festival rows
    prelim_rows = set()
    for fest in sorted(fest_rows):
        for fid, v, d, t in sorted({tuple(x) for x in fest_rows[fest]}):
            if not (floor <= d <= end):
                continue
            rec = [fest, fid, v, d, t]
            if v in festival_venues:
                cells[(fid, v, d)].add(t)
                info["confirmed"].append(rec)
                continue
            listed = own_times(fid, v, d)
            if listed:
                info["listed" if t in listed else "contradicted"].append(rec)
                continue
            if not pf.get(v):
                pf[v] = floor                     # the app reads no programme of this venue
            cells[(fid, v, d)].add(t)
            others = sorted(slot_films.get((v, d, t), set()) - {fid})
            if others:
                info["clash"].append(rec + [others])
            if d < pf[v]:
                prelim_rows.add((fid, v, d))
                info["prelim_row"].append(rec)
            else:
                info["prelim_date"].append(rec)
    # 3. a row marked preliminary per row last run stays marked while it stands
    for fid, v, d in prev_prelim_rows or ():
        if (cells.get((fid, v, d)) and v not in festival_venues and not own_times(fid, v, d)
                and pf.get(v) and d < pf[v] and floor <= d <= end):
            prelim_rows.add((fid, v, d))
    last = max((b for _a, b in spans), default=None)
    if last:
        for v in festival_venues:
            pf[v] = max(_day_after(last), floor)
    out = [[fid, v, d, sorted(ts)] for (fid, v, d), ts in cells.items() if ts]
    out.sort(key=lambda r: (r[1], r[2], r[0]))
    return out, pf, sorted([list(x) for x in prelim_rows]), info


def festival_venue_outcome(venue, rows, fest_fresh, fest_report, fest_rows, prev_fest_rows,
                           policy, floor):
    """One festival venue after the festival merge, under the owner's stale rule
    (venue_state.py). Pure — no network, no state written.

    A festival venue has no programme of its own: the festivals are its official
    source. A row there that no festival vouched for THIS run — its festival could
    not be read (kept from last run), was read only in part, or no festival lists
    it any more — makes the venue PRELIMINARY at once; once the venue has had no
    good festival read for more than KEEP_DAYS days those rows are removed.
    rows        SHOWTIMES after merge_festival_rows
    fest_fresh  {festival: {(fid, venue, date)}} read and vouched for this run
    fest_rows / prev_fest_rows  each festival's rows this run / last run
    policy      callable() -> venue_state.kept_policy(...) for this venue,
                asked only when something is kept
    Returns (rows, outcome): {"status": "festival" | "unreachable", "why",
    "prelim_from" (floor, or None = the merge's), "kept": rows held unvouched,
    "policy", "ok": True (read and vouched) | False | None (nothing to read),
    "fresh": the vouched (fid, venue, date)}."""
    fresh_v = {k for keys in fest_fresh.values() for k in keys if k[1] == venue}
    kept_v = [r for r in rows if r[1] == venue and (r[0], venue, r[2]) not in fresh_v]
    failing = sorted(f for f, r_ in fest_report.items() if r_.get("status") != "official"
                     and any(x[1] == venue for x in list(prev_fest_rows.get(f) or [])
                             + list(fest_rows.get(f) or [])))
    if not kept_v and not failing:
        return rows, {"status": "festival", "why": None, "prelim_from": None, "kept": [],
                      "policy": None, "ok": True if fresh_v else None, "fresh": fresh_v}
    pol = policy()
    why = ("festival programme not read: " + ", ".join(
               f"{f} ({fest_report[f].get('error') or fest_report[f].get('status')})" for f in failing)
           if failing else "rows no festival vouched for this run")
    if pol.get("expired"):
        rows = [r for r in rows if r[1] != venue or (r[0], venue, r[2]) in fresh_v]
        kept_v = []
    return rows, {"status": "unreachable", "why": why, "prelim_from": floor, "kept": kept_v,
                  "policy": pol, "ok": False, "fresh": fresh_v}


def festival_ticket_links(screens, fresh, rows):
    """{(fid, venue): url} for festival rows. screens: [(fid, venue, date, ticket,
    film page)] of the festival rows shown; fresh: the (fid, venue) pairs the
    venue's own programme linked this run — those keep the venue's link; rows: the
    final SHOWTIMES. VLINKS holds ONE link per film and venue, used for every date,
    so a screening's own ticket page is used only when that film has exactly one
    screening at the venue; otherwise the festival's film page, which lists every
    date with its own buy button (a single ticket page would sell the wrong date)."""
    from collections import defaultdict
    slots = defaultdict(set)
    for r in rows:
        for t in r[3]:
            slots[(r[0], r[1])].add((r[2], t))
    by = defaultdict(lambda: {"tickets": set(), "pages": set()})
    for fid, v, d, ticket, page in screens:
        b = by[(fid, v)]
        if ticket and allowed_festival_link(v, ticket):
            b["tickets"].add(ticket)
        if page and allowed_festival_link(v, page):
            b["pages"].add(page)
    out = {}
    for k, b in by.items():
        if k in fresh:
            continue
        if len(slots.get(k, ())) == 1 and len(b["tickets"]) == 1:
            out[k] = next(iter(b["tickets"]))
        elif b["pages"]:
            out[k] = sorted(b["pages"])[0]
    return out


_CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def _has_cyrillic(s):
    return bool(_CYRILLIC.search(s or ""))


def festival_details(film, rec, fi, tmdb, has_link_poster):
    """film_info.json fields from a festival's film page, ONLY where the app has
    nothing: never over the film's own record (seed or minted), an existing
    film_info value, or TMDB's (ovBg, dir, cast, a poster); a poster also yields to
    an og:image already harvested (film_links_posters.json). Returns (entry, the
    fields gained); `fsrc` records the festival page a gained field came from."""
    entry, gained = dict(fi or {}), []
    rec, tm = rec or {}, tmdb or {}

    def put(field, value, *better):
        if value and not entry.get(field) and not any(better):
            entry[field] = value
            gained.append(field)

    # Festival's own BG title (properly cased, without cinema prefix): stored as a
    # display hint only — NEVER overwrites FILMS.bg, ids, or FILMS.en (those come
    # from inject_films.py and inject_data.py).  `title_bg` is written
    # unconditionally (overrides a stale value on re-run) so a corrected festival
    # page is picked up on the next refresh.
    if film.get("title_bg"):
        entry["title_bg"] = film["title_bg"]
        if "title_bg" not in gained:
            gained.append("title_bg")
    # Festival's official EN title: `title_en` from the festival record when set;
    # otherwise the `original` field when it is entirely Latin-script (no Cyrillic).
    _fen = film.get("title_en") or (
        film.get("original")
        if film.get("original") and not _has_cyrillic(film["original"])
        else None
    )
    if _fen:
        entry["title_en"] = _fen
        if "title_en" not in gained:
            gained.append("title_en")
    put("synBg", film.get("syn_bg"), rec.get("synBg"), tm.get("ovBg"))
    put("synEn", film.get("syn_en"), rec.get("synEn"), tm.get("ov"))
    put("dir", film.get("director"), rec.get("director"), tm.get("dir"))
    put("cast", film.get("cast"), rec.get("cast"), tm.get("cast"))
    put("country", film.get("country"), rec.get("country"))
    put("year", _pos_int(film.get("year")), rec.get("year"))
    put("runtime", _pos_int(film.get("runtime")), rec.get("runtime"))
    if film.get("genres_text") and not rec.get("genres"):
        try:
            from fetch_film_info import map_genres
            put("genres", map_genres(film["genres_text"]))
        except Exception:
            pass
    poster = film.get("poster")
    if poster:
        try:
            from posterpolicy import reject_reason
            if reject_reason("", poster):
                poster = None
        except ImportError:
            pass
    put("img", poster, tm.get("poster_path"), has_link_poster)
    if gained:
        entry["fsrc"] = film.get("url")
    return entry, gained


# --- theatres: the same rule, theatre by theatre -----------------------------
# official_theatres.py reads each theatre's own programme; theatre.art.bg is the
# aggregator. Its rows are attributed to a theatre ONLY by the theatre id in the
# listing's own links (never by title — the same play runs at several theatres),
# and only ids verified live against the listing's venue name are mapped
# (2026-10-08, ten dates sampled). Every other id (Свободен театър, THEATRO,
# Бонини, БГ Комедия…) is a venue the app does not list and is ignored.
THEATRE_ART_IDS = {
    "1": "sofia-th",      # ТЕАТЪР СОФИЯ
    "3": "zad-kanala",    # МАЛЪК ГРАДСКИ ТЕАТЪР "ЗАД КАНАЛА"
    "4": "mladezhki",     # МЛАДЕЖКИ ТЕАТЪР НИКОЛАЙ БИНЕВ
    "6": "tba",           # ТЕАТЪР "БЪЛГАРСКА АРМИЯ"
    "8": "th199",         # ТЕАТЪР 199 "ВАЛЕНТИН СТОЙЧЕВ"
    "10": "kuklen",       # СТОЛИЧЕН КУКЛЕН ТЕАТЪР
    "11": "vazrazhdane",  # ТЕАТЪР ВЪЗРАЖДАНЕ
    "14": "sfumato",      # ТЕАТРАЛНА РАБОТИЛНИЦА СФУМАТО
    "22": "atelie313",    # ТЕАТЪР АТЕЛИЕ 313
    "90": "derida",       # ДЕРИДА ДЕНС ЦЕНТЪР
    "173": "citymark",    # СИТИ МАРК АРТ ЦЕНТЪР
}
# Order in which official theatre titles are resolved and minted (stable ids).
THEATRE_ORDER = ("national", "sofia-th", "th199", "sfumato", "tba", "zad-kanala", "vazrazhdane",
                 "mladezhki", "kuklen", "toplo", "citymark", "satira", "iam", "artvent",
                 "salzaismyah", "atelie313", "natfiz", "new-ndk", "derida", "opera")
# A theatre whose rows carry a sale status as a 6th PERFORMANCES column (DESIGN_SPEC §2.1.5:
# the opera's "soldout" / "notyet", the shape FESTROWS uses). Every other row is 5 long, and
# so is an opera row on sale or of unknown status. Only this run's official rows carry it:
# a kept (previous) row never does.
SALE_THEATRES = {"opera"}
SALE_STATES = ("soldout", "notyet")
# A theatre whose productions are told apart by the source's own id (meta key), not by the
# title: operasofia.bg lists two productions as КАРНАВАЛЪТ НА ЖИВОТНИТЕ (/repertoire/1088 in
# the Chamber hall, /repertoire/1108 on the main stage). Each id gets its own show (the
# minted record keeps the id as "source_id" in theatre_shows.json, never in SHOWS). One map,
# official_theatres' own (its finish() de-duplicates such a venue's rows per id too).
SOURCE_ID_KEY = OT.SOURCE_ID_KEY
_EURO = re.compile(r"(\d{1,4}(?:[.,]\d{1,2})?)\s*(?:€|евро|eur)", re.I)
# "от 6.00 до 7.00 €" (theatre.art.bg): the currency is printed after the upper bound only
_EURO_RANGE = re.compile(r"(\d{1,4}(?:[.,]\d{1,2})?)\s*(?:€\s*)?(?:до|[-–—])\s*"
                         r"\d{1,4}(?:[.,]\d{1,2})?\s*(?:€|евро|eur)", re.I)


def theatre_price(price):
    """The price a performance row shows, in the app's euro style. Сатирата
    prints 'лв./€' pairs per category ('35.20 лв./18.00 €, 43.03 лв./22.00 €'),
    theatre.art.bg 'от 6.00 до 7.00 €': the euro amounts become '18,00 €' or a
    range '18,00–22,00 €'. Nothing is
    converted or invented — a price without a euro amount is shown as printed
    when short, else not at all."""
    if not price:
        return None
    vals = []
    for m in list(_EURO_RANGE.finditer(str(price))) + list(_EURO.finditer(str(price))):
        try:
            v = float(m.group(1).replace(",", "."))
        except ValueError:
            continue
        if v > 0 and v not in vals:
            vals.append(v)
    fmt = lambda v: f"{v:.2f}".replace(".", ",")
    if vals:
        lo, hi = min(vals), max(vals)
        if lo != hi:
            return f"{fmt(lo)}–{fmt(hi)} €"
        lone_from = re.match(r"\s*от\b", str(price), re.I) and not re.search(r"\bдо\b", str(price), re.I)
        return f"{'от ' if lone_from else ''}{fmt(lo)} €"      # 'от 8.00 €' is a minimum
    p = re.sub(r"\s+", " ", str(price)).strip()
    return p if 0 < len(p) <= 24 and "лв" not in p else None


def resolve_theatre_rows(index, results, mint, source_ids=None):
    """Map every official theatre row (inside and outside the covered range) to
    a show of the SAME theatre, minting a show for a production no rule can
    place. results: {theatre: official_theatres result}; mint: callable(
    display_title, theatre, url, meta) -> show id (it must also add the show to
    `index`; meta: {"title_en", "genres"} as the source gives them, else None, plus
    "source_id" for a SOURCE_ID_KEY theatre). Returns ({theatre: {"rows": [(sid, date,
    time, meta, title)], "extra_rows": [...]}}, [minted ids]).

    A SOURCE_ID_KEY theatre (the opera) is resolved per (title, source id): source_ids
    {(theatre, source id): show id} (the minted records' "source_id"; updated in place
    with this run's mints) names a production's show first; a title match is taken only
    when that show belongs to no other source id; else the production is minted, so two
    productions with one title are two shows, each with its own page."""
    source_ids = {} if source_ids is None else source_ids
    slots = defaultdict(list)                       # (title, theatre, source id) -> [(date, time, meta)]
    for v, res in results.items():
        key = SOURCE_ID_KEY.get(v)
        for part in ("rows", "extra_rows"):
            for title, d, t, meta in res.get(part) or []:
                sid_ = str((meta or {}).get(key) or "") or None if key else None
                slots[(title, v, sid_)].append((d, t, meta or {}))
    rank = {v: i for i, v in enumerate(THEATRE_ORDER)}
    order = sorted(slots, key=lambda tv: (rank.get(tv[1], 99), tv[1], tv[0], tv[2] or ""))
    resolved = {}

    def claimed(sid, v, src):
        """Another production (source id) of theatre v already has this show."""
        return any(th == v and s2 != src and index.canonical(x) == sid
                   for (th, s2), x in source_ids.items()) or any(
            k[1] == v and k[2] != src and k[2] is not None and x == sid for k, x in resolved.items())

    def place(tv):
        title, v, src = tv
        if src is not None:
            known = source_ids.get((v, src))
            if known and index.canonical(known) in index.shows:
                return index.canonical(known)
        sid, _rule = index.resolve(title, v)
        if sid and src is not None and claimed(sid, v, src):
            return None
        return sid

    pending = []
    for tv in order:
        sid = place(tv)
        if sid:
            resolved[tv] = sid
            if tv[2] is not None:
                source_ids.setdefault((tv[1], tv[2]), sid)
        else:
            pending.append(tv)
    minted = []
    while pending:
        v, k, src = pending[0][1], OT.normalise_show_title(pending[0][0]), pending[0][2]
        members = [tv for tv in pending if tv[1] == v and tv[2] == src and OT.normalise_show_title(tv[0]) == k]
        first = min((s for m in members for s in slots[m]), key=lambda s: (s[0], s[1]))
        spellings = [m[0] for m in members for _ in slots[m]]
        # the source's English title and genres (operasofia.bg), from the first row that has them
        ordered = sorted((s for m in members for s in slots[m]), key=lambda s: (s[0], s[1]))
        meta = {k: next((s[2][k] for s in ordered if s[2].get(k)), None) for k in ("title_en", "genres")}
        if src is not None:
            meta["source_id"] = src
        sid = mint(SI.choose_display(spellings), v, first[2].get("url"), meta)
        minted.append(sid)
        for m in members:
            resolved[m] = sid
        if src is not None:
            source_ids[(v, src)] = sid
        still = []
        for tv in pending:
            if tv in members:
                continue
            sid2 = place(tv)
            if sid2:
                resolved[tv] = sid2
                if tv[2] is not None:
                    source_ids.setdefault((tv[1], tv[2]), sid2)
            else:
                still.append(tv)
        pending = still
    out = {}
    for v, res in results.items():
        key = SOURCE_ID_KEY.get(v)
        out[v] = {part: [(resolved[(title, v, (str((meta or {}).get(key) or "") or None) if key else None)],
                          d, t, meta or {}, title)
                         for title, d, t, meta in res.get(part) or []]
                  for part in ("rows", "extra_rows")}
    return out, minted


def refresh_source_shows(records, resolved, today_iso):
    """Every night, what a SOURCE_ID_KEY theatre (the opera) prints for its productions,
    copied onto their minted records (theatre_shows.json, merged into SHOWS by
    inject_shows.py), so a show minted on an earlier night follows its source:
      * titleEn, genres: from the first upcoming row that has them (the mint rule); kept
        when no row has them tonight (an English page that failed is not "no title");
      * subtitle: verbatim, when every upcoming row prints the same one; else the words
        they all print before a closing conductor/director credit (only the conductor
        changes by night); else none (a missing value beats one night's line);
      * subtitleEn: the same rule over the English calendar's lines (meta "subtitle_en", the
        pages fetch_opera already reads); a row without one counts as a different line;
      * facts: the production pass's meta "facts" (official_theatres.opera_production_pass),
        as they are; none when no row carries them;
      * baked: true for a production whose banner prints its title (OT.OPERA_BAKED).
    resolved: resolve_theatre_rows' {theatre: {"rows"/"extra_rows": [(sid, date, time,
    meta, title)]}}. A show with no upcoming row tonight is left as it is. Returns the
    ids whose record changed."""
    by = defaultdict(list)
    for v, parts in (resolved or {}).items():
        if v not in SOURCE_ID_KEY:
            continue
        for part in ("rows", "extra_rows"):
            for sid, d, t, meta, _title in parts.get(part) or []:
                if d >= today_iso:
                    by[sid].append((d, t, meta or {}))
    changed = []
    for sid, rows in by.items():
        rec = records.get(sid)
        if not isinstance(rec, dict):
            continue
        rows.sort(key=lambda r: (r[0], r[1]))
        before = json.dumps(rec, sort_keys=True, ensure_ascii=False)
        metas = [m for _d, _t, m in rows]
        t_en = next((m["title_en"] for m in metas if isinstance(m.get("title_en"), str) and m["title_en"]), None)
        if t_en:
            rec["titleEn"] = t_en
        genres = next((list(m["genres"]) for m in metas if isinstance(m.get("genres"), list) and m["genres"]), None)
        if genres:
            rec["genres"] = genres
        for key, field in (("subtitle", "subtitle"), ("subtitle_en", "subtitleEn")):
            subs = {(m.get(key) or "").strip() for m in metas}
            bases = {OT.opera_subtitle_base(x) for x in subs}
            # shown without a closing conductor/director credit: the sheet lists it under За спектакъла
            sub = next(iter(bases)) if len(bases) == 1 else ""
            if sub:
                rec[field] = sub
            else:
                rec.pop(field, None)
        facts = next((m["facts"] for m in metas if isinstance(m.get("facts"), dict) and m["facts"]), None)
        if facts:
            rec["facts"] = dict(facts)
        else:
            rec.pop("facts", None)
        if str(rec.get("source_id") or "") in OT.OPERA_BAKED:
            rec["baked"] = True
        else:
            rec.pop("baked", None)
        if json.dumps(rec, sort_keys=True, ensure_ascii=False) != before:
            changed.append(sid)
    return changed


# Where an official programme says a listing it excludes is staged — the host
# part of the reason, in the wording official_theatres.py uses.
_HOST_PATTERNS = (re.compile(r"^staged at (.+?)\s*\(co-production", re.I),     # Театър София
                  re.compile(r"^at (.+?),\s*(?:софия|sofia)\s*$", re.I),        # Възраждане
                  re.compile(r"^Sofia, other venue:\s*(.+)$", re.I))            # Artvent
# A distinctive part of each theatre's name (folded) → its id.
HOST_NAMES = {"сълза и смях": "salzaismyah", "народен театър": "national", "театър софия": "sofia-th",
              "театър 199": "th199", "сфумато": "sfumato", "българска армия": "tba",
              "зад канала": "zad-kanala", "възраждане": "vazrazhdane", "младежки театър": "mladezhki",
              "куклен театър": "kuklen", "топлоцентрала": "toplo", "сити марк": "citymark",
              "сатиричен театър": "satira", "натфиз": "natfiz", "нов театър": "new-ndk",
              "дерида": "derida", "i am studio": "iam", "ателие 313": "atelie313", "artvent": "artvent"}


def _fold_name(text):
    return re.sub(r"\s+", " ", re.sub(r"[„“”\"'«»().,:;!?\-–—/]", " ", (text or "").lower())).strip()


def excluded_host(reason, source):
    """The theatre id an excluded listing is staged at, when its reason names
    exactly one theatre the app lists (other than the source), else None."""
    for pat in _HOST_PATTERNS:
        m = pat.match(reason or "")
        if m:
            folded = _fold_name(m.group(1))
            hits = {tid for name, tid in HOST_NAMES.items() if name in folded} - {source}
            return hits.pop() if len(hits) == 1 else None
    return None


def rehome_excluded(results):
    """A performance one theatre lists but stages at ANOTHER theatre the app
    lists (Театър София's co-productions at Сълза и смях) is the host's
    performance: it is added to the host's official rows — inside the host's
    covered range as part of its programme (two official lists, one venue),
    after it as an extra (preliminary) row — unless the host lists that title on
    that date itself (its own entry wins). It stays excluded at the source.
    results: {theatre: official_theatres result} (host rows are appended in
    place). Returns [(source, host, title, date, time, outcome)]."""
    moved = []
    for src, res in list(results.items()):
        for title, d, tm, why in res.get("excluded") or []:
            host = excluded_host(why, src)
            if not host or not tm:
                continue
            hres = results.get(host)
            if hres is None:
                moved.append((src, host, title, d, tm, "host programme not read — not added"))
                continue
            key = OT.normalise_show_title(title)
            if any(r[1] == d and OT.normalise_show_title(r[0]) == key
                   for r in hres["rows"] + hres["extra_rows"]):
                moved.append((src, host, title, d, tm, "the host lists it itself"))
                continue
            part = "rows" if hres["covered_from"] <= d <= hres["covered_to"] else "extra_rows"
            hres[part] = hres[part] + [OT.mkrow(title, d, tm, listed_by=src)]
            moved.append((src, host, title, d, tm, "added inside the host's covered range"
                          if part == "rows" else "added as a preliminary row"))
    return moved


def confirm_cut_days(res, agg_rows, agg_dates, same_show):
    """A day a theatre's own list may show only in part (Театър 199's page
    boundary, res["confirm_by_aggregator"]) is covered when theatre.art.bg's
    verified page for that day lists this theatre and everything it lists is
    already among the theatre's own rows for the day (same show, same time).
    agg_rows: [(title, date, time, ...)] of this theatre. Mutates res; returns
    the confirmed days."""
    done = []
    for day in res.get("confirm_by_aggregator") or []:
        if day != _day_after(res["covered_to"]) or day not in agg_dates:
            continue
        agg = [(r[0], r[2]) for r in agg_rows if r[1] == day]
        own = [r for r in res["extra_rows"] if r[1] == day]
        if agg and own and all(any(tm == r[2] and same_show(t, r[0]) for r in own) for t, tm in agg):
            res["rows"] = res["rows"] + own
            res["extra_rows"] = [r for r in res["extra_rows"] if r[1] != day]
            res["covered_to"] = day
            res["notes"] = res.get("notes", []) + [f"{day}: confirmed — theatre.art.bg lists nothing "
                                                    f"more for the day than the theatre's own list"]
            done.append(day)
        else:
            res["notes"] = res.get("notes", []) + [f"{day}: not confirmed by theatre.art.bg — preliminary"]
    return done


# "ФЕЯТА ОТ ЗАХАРНИЦАТА ГОСТУВА В ТЕАТЪР СЪЛЗА И СМЯХ": this theatre's production
# staged at ANOTHER venue — not a performance here. ("Тяло в лед - Гостува
# ДТ-Русе", a visiting company playing here, has no "в".)
_GUEST_ELSEWHERE = re.compile(r"\bгостува\s+в\b", re.I)


def mint_aggregator_titles(index, theatre, rows, first_day, end, excluded_titles, mint):
    """Owner's rule: what a venue has not published yet is SHOWN, marked
    preliminary. So a theatre.art.bg title in a theatre's preliminary range
    (first_day..end — after its covered range, or the whole window for a
    theatre with no programme of its own) that matches no show of THAT theatre
    is minted like an official title: the theatre is the listing's own theatre
    id, the title as published minus decorations, the listing's theatre.art.bg
    event page as its link. Never minted: a title the theatre's own programme
    excludes (staged elsewhere, touring, cancelled) or one the listing itself
    says is staged at another venue. rows: [(title, date, time, hall, buy link,
    event page, price)]; mint: callable(display_title, theatre, url) -> show id
    (it must add the show to `index`). Returns the minted ids."""
    pending = defaultdict(list)                      # key -> [(title, date, time, page)]
    for title, d, t, _hall, _link, page, _price in rows:
        if not (first_day <= d <= end) or index.resolve(title, theatre)[0]:
            continue
        key = OT.normalise_show_title(title)
        if not key or key in excluded_titles or _GUEST_ELSEWHERE.search(title):
            continue
        pending[key].append((title, d, t, page))
    minted = []
    for key in sorted(pending, key=lambda k: (min((i[1], i[2]) for i in pending[k]), k)):
        items = pending[key]
        if index.resolve(items[0][0], theatre)[0]:  # placed meanwhile (a sibling spelling)
            continue
        first = min(items, key=lambda i: (i[1], i[2]))
        minted.append(mint(SI.choose_display([i[0] for i in items]), theatre, first[3]))
    return minted


def retitle_minted(minted, spellings):
    """New titles for minted show records: the theatre's own spelling of the
    same title, minus decorations. A record minted by an earlier run often
    carries the aggregator's ALL-CAPS, decorated wording ('ГОСПОДИН КОЛПЕРТ
    ПРЕМИЕРА', '"КАНКУН"', '… ПОСЛЕДНО ПРЕДСТАВЛЕНИЕ') — a premiere label printed
    on every performance is wrong. Only spellings with the record's own key are
    considered, so matching never changes. minted: {sid: record}; spellings:
    {sid: [titles the official programmes printed this run]}. Returns
    {sid: (old, new)}; hand-curated catalogue records are never passed in."""
    out = {}
    for sid, rec in minted.items():
        old = rec.get("title") or ""
        key = OT.normalise_show_title(old)
        if not key:
            continue
        same = [t for t in spellings.get(sid, []) if OT.normalise_show_title(t) == key]
        new = SI.choose_display(same + [old]) if same else SI.display_title(old)
        if new and new != old and OT.normalise_show_title(new) == key:
            out[sid] = (old, new)
    return out


def merge_theatre_venue(venue, status, official_rows, coverage, extra_rows, agg_rows, agg_dates,
                        prev_rows, prev_prelim, floor, end, excluded_keys=(),
                        confirmed_to=None, expired=False):
    """One theatre's PERFORMANCES rows and PRELIM_FROM date. Pure — no network.

    status        "official"    coverage=(from, to): official_rows inside it are
                                the theatre's whole programme for those dates
                  "unreachable" the official source failed (or failed its
                                self-check) this run: every row is PRELIMINARY
                                from today. Every previous row is kept;
                                theatre.art.bg only ADDS rows on dates read that
                                the kept rows do not cover (no kept row, and after
                                confirmed_to — the last date the theatre's own
                                programme vouched for when last read). The same
                                show on a kept date at another time is logged
                                (info["conflicts"]); the kept row stays. Expired
                                (no successful read for more than
                                venue_state.KEEP_DAYS days): theatre.art.bg alone.
                  "none"        no official source: aggregator rows only, all
                                preliminary from today
    official_rows, extra_rows   [(show, date, time, hall, price[, sale])]; extra rows are
                  official performances outside the covered range (a month the
                  theatre has only partly entered, the edge of a paginated
                  window) — they confirm themselves but never remove anything
    agg_rows      [(show or None, title, date, time, hall[, price])] — theatre.art.bg
                  rows attributed to this theatre by its theatre id
    agg_dates     dates whose theatre.art.bg page was read this run; on a date
                  that was not read the previous rows stand in for it
    prev_rows     last run's PERFORMANCES rows of this theatre
    excluded_keys {(show, date, time)} the theatre lists but that are not
                  performances at this venue (touring, off-site, cancelled):
                  never shown, whichever source repeats them
    Returns (rows, prelim_from, info). Rows are [show, date, time, hall, price],
    never dated before `floor` or after `end`; an official row of this run with a sale
    state (SALE_STATES, a SALE_THEATRES venue) adds it as a 6th column. A kept or
    aggregator row never has one: a stale "sold out" / "not yet" is never shown."""
    info = {"status": status, "discarded": [], "added": 0, "prelim_rows": 0,
            "unplaced": [], "excluded_blocked": 0}
    cells = {}
    excluded_keys = set(excluded_keys or ())

    def put(sid, d, t, hall=None, price=None, official=False, sale=None):
        k = (sid, d, t)
        if not sid or not (floor <= d <= end) or k in cells:
            return False
        if not official and k in excluded_keys:
            info["excluded_blocked"] += 1
            return False
        cells[k] = [sid, d, t, hall, price]
        if official and venue in SALE_THEATRES and sale in SALE_STATES:
            cells[k].append(sale)
        return True

    def finish(prelim):
        return sorted(cells.values(), key=lambda r: (r[1], r[2], r[0])), prelim, info

    def keep_prev(r):
        return put(r[0], r[1], r[2], r[3] if len(r) > 3 else None, r[4] if len(r) > 4 else None)

    if status == "unreachable":
        conf = None if expired else (confirmed_to or (_day_before(prev_prelim) if prev_prelim else None))
        info["kept"], info["conflicts"] = 0, []
        held = {}                                     # date -> {show: [times]} kept on it
        if not expired:
            for r in prev_rows:
                if keep_prev(r):
                    info["kept"] += 1
                    held.setdefault(r[1], {}).setdefault(r[0], []).append(r[2])
        for sid, title, d, t, hall, *price in agg_rows:
            if d not in agg_dates or not (floor <= d <= end):
                continue
            if not expired and (d in held or (conf and d <= conf)):
                if sid in held.get(d, {}) and t not in held[d][sid]:
                    info["conflicts"].append([d, sid, sorted(held[d][sid]), t])   # the kept row wins
                continue
            if not sid:
                info["unplaced"].append([d, t, title])
            else:
                put(sid, d, t, hall, price[0] if price else None)
        info["prelim_rows"] = len(cells)
        return finish(floor)

    if status == "none":
        for sid, title, d, t, hall, *price in agg_rows:
            if d not in agg_dates or not (floor <= d <= end):
                continue
            if not sid:
                info["unplaced"].append([d, t, title])
            elif put(sid, d, t, hall, price[0] if price else None):
                info["prelim_rows"] += 1
        for r in prev_rows:
            if r[1] not in agg_dates and not expired and keep_prev(r):
                info["prelim_rows"] += 1
        return finish(floor)

    cf, ct = max(coverage[0], floor), min(coverage[1], end)
    official = set()
    for sid, d, t, hall, price, *sale in official_rows:
        if cf <= d <= ct:
            official.add((sid, d, t))
            put(sid, d, t, hall, price, official=True, sale=sale[0] if sale else None)
    extras = set()                                    # (show, date) the theatre itself lists after ct
    for sid, d, t, hall, price, *sale in extra_rows:
        if ct < d <= end:
            extras.add((sid, d))
            if put(sid, d, t, hall, price, official=True, sale=sale[0] if sale else None):
                info["prelim_rows"] += 1
        elif floor <= d < cf:
            # official, but on a day the source does not vouch for completely
            # (Театър 199's "today" card sits outside its list)
            put(sid, d, t, hall, price, official=True, sale=sale[0] if sale else None)
    agg_seen, agg_days = set(), set()
    for sid, title, d, t, hall, *_price in agg_rows:
        if cf <= d <= ct:
            agg_days.add(d)
            agg_seen.add((sid, d, t))
            if sid is None or (sid, d, t) not in official:
                info["discarded"].append([d, t, title, sid])
    info["added"] = sum(1 for k in official if k[1] in agg_days and k not in agg_seen)
    for sid, title, d, t, hall, *price in agg_rows:
        if ct < d <= end and d in agg_dates:
            if not sid:
                info["unplaced"].append([d, t, title])
            elif (sid, d) not in extras and put(sid, d, t, hall, price[0] if price else None):
                info["prelim_rows"] += 1                  # (the theatre's own row wins that show/day)
    for r in prev_rows:
        if ct < r[1] <= end and r[1] not in agg_dates and (r[0], r[1]) not in extras and keep_prev(r):
            info["prelim_rows"] += 1
    if cf > floor and prev_prelim:
        # the published range starts after today: keep only what the previous
        # run had confirmed for those days, never aggregator rows.
        for r in prev_rows:
            if floor <= r[1] < cf and r[1] < prev_prelim:
                keep_prev(r)
    return finish(_day_after(ct))


def superseded_films(cinema_films, index, showtimes):
    """Minted film records with no showtimes this run that another film now
    stands for — a curated alias sends the title elsewhere, or a catalogue film
    (or a minted film that is on screen) has the same key. Such a record is a
    leftover of an earlier spelling ('Магьосника от Кремъл', 'КИНОКЛАСИКИ: КОСА
    | 1979 |') and only lingers as an empty card. Returns {fid: (successor, rule)}.
    A minted film that merely has no screenings this week is kept."""
    on_screen = {r[0] for r in showtimes}
    out = {}
    for fid, rec in cinema_films.items():
        if fid in on_screen:
            continue
        succ, rule = index.resolve(rec.get("bg") or "", rec.get("source"),
                                   {"year": rec.get("year")}, fuzzy=False)
        if not succ or succ == fid:
            continue
        if rule == "alias" or succ not in index.minted or succ in on_screen:
            out[fid] = (succ, rule)
    return out


def _read_json(path):
    """A JSON object file, or {} when it is missing or unreadable."""
    try:
        v = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def fill_minted_facts(cinema_films, resolved):
    """Empty runtime / year of a minted film from its rows on the venues' own
    programmes this run, where they all agree (runtimes within 3 min, one year).
    A record minted from a page without them (Одеон) learns them from Cinema
    City's, so the next run's duplicate check has them. Returns the ids filled."""
    seen = {}
    for rows in resolved.values():
        for fid, _d, _t, meta, _title in rows:
            if fid in cinema_films:
                for k in ("runtime", "year"):
                    try:
                        v = int(str((meta or {}).get(k) or "").strip()[:4])
                    except ValueError:
                        continue
                    seen.setdefault((fid, k), []).append(v)
    filled = []
    for (fid, k), vals in sorted(seen.items()):
        rec = cinema_films[fid]
        if rec.get(k) or not vals:
            continue
        ok = (max(vals) - min(vals) <= 3 and 20 <= min(vals) <= 400) if k == "runtime" \
            else (len(vals) == 1 and 1890 <= min(vals) <= 2100)
        if ok:
            from collections import Counter
            rec[k] = sorted(Counter(vals).items(), key=lambda kv: (-kv[1], kv[0]))[0][0]  # most rows say it
            filled.append(fid)
    return sorted(set(filled))


def read_const_obj(page, name):
    """A `const NAME = {...};` object on one line of the data block, or {}."""
    m = re.search(r"^const %s\s*=\s*(\{.*?\});\s*$" % name, page, re.M)
    if not m:
        return {}
    try:
        v = json.loads(m.group(1))
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def show_page_of(m):
    """The performance-neutral link an official row gives its show: the show's own page
    ("page") when the row's link is one performance's ("buy", or a link of that shape:
    OT.is_performance_link), else the row's link. None when it has no such link: one
    performance's purchase page is never a show's link (per-performance links: later)."""
    if m.get("buy") or OT.is_performance_link(m.get("url")):
        p = m.get("page") or OT.derived_show_page(m.get("buy") or m.get("url"))
        return p if p and not OT.is_performance_link(p) else None
    return m.get("url") or None


def theatre_link_choices(status, rr_rows, rr_extra_rows, agg_full, on_stage, existing=None, window=None):
    """Return (th_links, agg_sids): {sid: url} dict and set of sids whose links
    came FROM the theatre.art.bg aggregator (not from the venue's own programme).

    status         "official" | "unreachable" | "none"
    rr_rows        list of (sid, d, t, m_dict, _) — official coverage rows
    rr_extra_rows  list of (sid, d, t, m_dict, _) — official extra rows
    agg_full       list of (sid, title, d, tm, hall, link, page, price)
                   — aggregator rows, price-keyed after P2D
    on_stage       set of sids present in the merged venue rows this run
    existing       optional {sid: url} pre-populated by minted-show logic

    Official rows win over aggregator pages.  For a show in official coverage
    its own performance-neutral URL is used (show_page_of: the show's page, never one
    performance's purchase page), that of its earliest performance in `window`
    ((first, last) day; rows outside it never set a link). A show whose rows give only
    performance links gets None (no link of its own: neutral_show_links then gives it the
    theatre's programme page) unless `existing` has a neutral one.  For a show only the aggregator lists (after coverage,
    or when status=="none") the theatre.art.bg event page is used.
    agg_sids contains only the sids that received an aggregator-page link, i.e.
    those not in official coverage — NOT official shows whose URL happens to be
    on theatre.art.bg (Sfumato's box office, etc.).
    """
    th_links = dict(existing or {})
    agg_sids = set()
    if status == "official":
        # Official URL always beats any pre-existing aggregator/minted link.
        chosen = {}
        for sid, d, t, m, _ in sorted(rr_rows + rr_extra_rows, key=lambda x: (x[1], x[2])):
            if sid not in on_stage or not (m.get("url") or m.get("page")):
                continue
            if window and not (window[0] <= d <= window[1]):
                continue
            u = show_page_of(m)
            if u or sid not in chosen:
                chosen[sid] = chosen.get(sid) or u
        for sid, u in chosen.items():
            if u or OT.is_performance_link(th_links.get(sid)) or sid not in th_links:
                th_links[sid] = u
        official_sids = {sid for sid, d, t, m, _ in rr_rows + rr_extra_rows}
        for sid, _t, d, tm, _h, _link, page, _p in sorted(agg_full, key=lambda x: (x[2], x[3])):
            if page and sid and sid in on_stage and sid not in official_sids and sid not in th_links:
                th_links[sid] = page
                agg_sids.add(sid)
    elif status == "none":
        for sid, _t, d, tm, _h, _link, page, _p in sorted(agg_full, key=lambda x: (x[2], x[3])):
            if page and sid and sid in on_stage and sid not in th_links:
                th_links[sid] = page
                agg_sids.add(sid)
    # "unreachable": no new links are set from official rows; minted-show
    # links (in existing) are kept; aggregator pages are not added (the
    # kept rows from the previous run already have their links).
    return th_links, agg_sids


# PLINKS (owner, 2026-11-04): each performance's own purchase page, where the theatre
# exposes one. Taken only from the link the theatre's own programme prints for that very
# row (the parsers' "buy"), or the kupi-bilet.php?p= link theatre.art.bg prints for that very
# listing of a theatre it sells for (ART_PLINK_THEATRES); never built from a URL pattern.
ART_PLINK_THEATRES = frozenset({"citymark", "atelie313", "derida", "kuklen", "th199", "sfumato"})
_ART_KUPI = re.compile(r"^https?://theatre\.art\.bg/kupi-bilet\.php\?(?:[^#]*&)?p=\d+", re.I)
_PLINK_DT = re.compile(r"(\d{4}-\d{2}-\d{2})(?:\||%7C)(\d{2}):(\d{2})", re.I)
_PLINK_DATE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")


def plink_matches(date, time_, url):
    """False when `url` spells a date (and time) other than the performance's own
    (Народен: …/YYYY-MM-DD|HH:MM:SS), or is not http(s); else True."""
    if not isinstance(url, str) or not re.match(r"https?://[^\s\"<>]+$", url):
        return False
    u = urllib.parse.unquote(url)
    m = _PLINK_DT.search(u)
    if m and (m.group(1), f"{m.group(2)}:{m.group(3)}") != (date, time_):
        return False
    return all(x == date for x in _PLINK_DATE.findall(u))


def performance_links(performances, official_rows, art_rows, prev, boxonly, read=(), no_carry=()):
    """PLINKS rows [[show, date, time, url], …], sorted.

    performances   this run's PERFORMANCES rows ([show, date, time, …])
    official_rows  (show, date, time, meta) of every theatre whose own programme was read
                   this run; meta["buy"] is the link the programme prints for that row
    art_rows       (show, theatre, date, time, link): theatre.art.bg listings, link its
                   kupi-bilet.php?p= for that listing (ART_PLINK_THEATRES only)
    prev           last run's PLINKS
    boxonly        this run's BOXONLY entries: such a performance never gets a link
    read           (show, date, time) this run's sources listed

    A link is used only for a performance this run writes, one link per performance (two
    different ones: none; the theatre's own programme before theatre.art.bg) and one
    performance per link (a link given for two performances names neither alone: none),
    and only when the date and time it spells are the row's own (plink_matches). Last
    run's link is kept only for a performance that still exists, is not box office only
    and that no source listed this run (its theatre unreachable) — and never for a show
    in no_carry (the opera's: its link stands for "on sale" tonight, DESIGN_SPEC §2.1.5,
    so a kept row shows "виж повече", never a stale "Купи")."""
    perf = {tuple(p[:3]) for p in performances if isinstance(p, (list, tuple)) and len(p) >= 3}
    box = {tuple(b[:3]) for b in boxonly}
    own, art, users = defaultdict(set), defaultdict(set), defaultdict(set)
    for sid, d, t, m in official_rows:
        u = (m or {}).get("buy")
        if sid and u:
            own[(sid, d, t)].add(u)
    for sid, v, d, t, link in art_rows:
        if sid and v in ART_PLINK_THEATRES and link and _ART_KUPI.match(link):
            art[(sid, d, t)].add(link)
    for src_ in (own, art):
        for k, us in src_.items():
            for u in us:
                users[u].add(k)
    out = {}
    for k in sorted(perf - box):
        us = own.get(k) or art.get(k) or set()
        if len(us) != 1:
            continue
        u = next(iter(us))
        if users[u] == {k} and plink_matches(k[1], k[2], u):
            out[k] = u
    used, read = set(out.values()), set(read)
    for e in prev or []:
        k = tuple(e[:3])
        if (k in perf and k not in box and k not in out and k not in read and len(e) > 3
                and k[0] not in no_carry
                and e[3] not in used and e[3] not in users and plink_matches(k[1], k[2], e[3])):
            out[k] = e[3]
            used.add(e[3])
    return sorted([list(k) + [u] for k, u in out.items()])


def read_plinks(page):
    """Last run's PLINKS entries [[show, date, time, url]] ([] when undeclared or malformed)."""
    m = re.search(r"^const PLINKS\s*=\s*(\[[^\n]*?\]);[ \t]*$", page, re.M)
    if not m:
        return []
    try:
        v = json.loads(m.group(1))
    except ValueError:
        return []
    return [list(x[:4]) for x in v if isinstance(x, list) and len(x) >= 4
            and all(isinstance(y, str) for y in x[:4])] if isinstance(v, list) else []


def write_plinks(page, entries):
    """Replace `const PLINKS=[…];` in the SOFIA-DATA block, or insert it on the line
    after `const BOXONLY=…;` (else `const PRELIM_ROWS=…;`) when not declared yet."""
    lit = json_for_script(sorted(entries, key=lambda e: e[:3]))
    m = re.search(r"^const PLINKS\s*=\s*\[[^\n]*?\];[ \t]*$", page, re.M)
    if m:
        return page[:m.start()] + f"const PLINKS={lit};" + page[m.end():]
    pr = (re.search(r"^const BOXONLY\s*=[^\n]*;[ \t]*$", page, re.M)
          or re.search(r"^const PRELIM_ROWS\s*=[^\n]*;[ \t]*$", page, re.M))
    if not pr:
        raise KeyError("PRELIM_ROWS")
    return page[:pr.end()] + f"\nconst PLINKS={lit};" + page[pr.end():]


# The theatre's programme page: a show whose source gives only performance purchase
# pages (no page of its own) links here, never another date's purchase page.
THEATRE_PROGRAMME = {
    "national": "https://www.nationaltheatre.bg/bg/programa",
    "sofia-th": "https://sofiatheatre.eu/program",
    "satira": "https://satirata.bg/program",
    "salzaismyah": "https://www.salzaismyah.bg/site/calendar",
    "sfumato": "http://sfumato.info/",
    "toplo": "https://toplocentrala.bg/program/performance",
    # НАТФИЗ has one page per PERFORMANCE (/event/<slug>/, /event/<slug>-2/ …) and none per
    # show: its shows link the event list, each performance its own page (PLINKS)
    "natfiz": "https://natfiz.bg/event/",
}
SHOW_PAGE_CHECKS = 80          # new show pages confirmed by GET per run (the rest next run)
SHOW_PAGE_SECONDS = 150


def neutral_show_links(links, theatre_of):
    """No show's LINKS entry names one performance: a show link that is None or a
    performance purchase page (OT.is_performance_link) becomes its theatre's programme
    page (THEATRE_PROGRAMME), else is removed (the app then opens BOOKING). Films and
    events are left alone. Returns the show ids changed."""
    changed = []
    for sid in sorted(links):
        th = theatre_of(sid)
        if th is None:
            continue
        u = links[sid]
        if u and not OT.is_performance_link(u):
            continue
        changed.append(sid)
        if OT.derived_show_page(u):
            links[sid] = OT.derived_show_page(u)
        elif THEATRE_PROGRAMME.get(th):
            links[sid] = THEATRE_PROGRAMME[th]
        else:
            links.pop(sid)
    return changed


def confirm_show_pages(links, new_pages, prev_links, get, cap=SHOW_PAGE_CHECKS, notes=None):
    """A show page taken from a programme for the first time (new_pages: {sid: url},
    a URL last run's LINKS did not have for that show) is used only when a GET answers it
    with a page that is not a login form; else the show gets None (neutral_show_links:
    the programme page). Nearest first by sid order, at most `cap` GETs, each URL once;
    the rest get None this run and are tried again on the next. get(url) -> response | None."""
    seen, n = {}, 0
    for sid in sorted(new_pages):
        u = new_pages[sid]
        if links.get(sid) != u or prev_links.get(sid) == u:
            continue
        if u not in seen:
            if n >= cap:
                seen[u] = False
            else:
                n += 1
                try:
                    r = get(u)
                except Exception:                      # noqa: BLE001 (any failure: not confirmed)
                    r = None
                final = str(getattr(r, "url", "") or u)
                seen[u] = r is not None and getattr(r, "status_code", 200) < 400 and "login" not in final.lower()
        if not seen[u]:
            links[sid] = None
            if notes is not None:
                notes.append(f"{sid}: show page not confirmed ({u}) — the programme page instead")
    return n


def drop_deep_vlinks(vlinks, booking):
    """Cinema City's per-film pages are chain-wide (every cinema, every date);
    the owner wants its ticket link to open the cinema's own page for the chosen
    date (BOOKING.deep). The UI prefers a VLINKS entry over BOOKING, so a venue
    whose BOOKING has `deep` gets no VLINKS. Returns (kept, deep venue ids)."""
    deep = {v for v, b in (booking or {}).items() if isinstance(b, dict) and b.get("deep")}
    return {k: u for k, u in vlinks.items() if k[1] not in deep}, deep


def write_prelim_from(page, prelim):
    """Replace `const PRELIM_FROM=…;` in the SOFIA-DATA block, or insert it on
    the line after `const VLINKS=…;` when the build does not declare it yet."""
    lit = json_for_script(prelim, sort_keys=True)
    m = re.search(r"^const PRELIM_FROM\s*=\s*\{[^\n]*?\};[ \t]*$", page, re.M)
    if m:
        return page[:m.start()] + f"const PRELIM_FROM={lit};" + page[m.end():]
    vl = re.search(r"^const VLINKS\s*=[^\n]*;[ \t]*$", page, re.M)
    if not vl:
        raise KeyError("VLINKS")
    return page[:vl.end()] + f"\nconst PRELIM_FROM={lit};" + page[vl.end():]


def read_prelim_from(page):
    m = re.search(r"^const PRELIM_FROM\s*=\s*(\{[^\n]*?\});[ \t]*$", page, re.M)
    if not m:
        return {}
    try:
        v = json.loads(m.group(1))
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def write_prelim_rows(page, prelim_rows):
    """Replace `const PRELIM_ROWS=[…];` in the SOFIA-DATA block, or insert it on the
    line after `const PRELIM_FROM=…;` when the build does not declare it yet."""
    lit = json_for_script(sorted(prelim_rows))
    m = re.search(r"^const PRELIM_ROWS\s*=\s*\[[^\n]*?\];[ \t]*$", page, re.M)
    if m:
        return page[:m.start()] + f"const PRELIM_ROWS={lit};" + page[m.end():]
    pf = re.search(r"^const PRELIM_FROM\s*=[^\n]*;[ \t]*$", page, re.M)
    if not pf:
        raise KeyError("PRELIM_FROM")
    return page[:pf.end()] + f"\nconst PRELIM_ROWS={lit};" + page[pf.end():]


def _http_or_none(u):
    return u if isinstance(u, str) and u.startswith(("https://", "http://")) else None


def theatre_box_office(status, rr_rows, written_rows, prev_entries, prev_rows=(), notes=None, first_run=False):
    """BOXONLY entries for one theatre: [show, date, time, alt, page] for each written
    performance the theatre does not sell online (owner, 2026-10-28: such a showing
    states it instead of offering "Купи билет"). Pure, no network.

    status "official": this run's official rows decide. Their meta "boxoffice" True
        lists the performance (alt = meta "boxoffice_alt", an online seller the
        production's own page names; page = meta "boxoffice_page"); False means it
        is sold online; absent or None (undetermined) keeps last run's entry for
        that very performance, if it had one.
    any other status: last run's entries of the performances still written.
    rr_rows       [(show, date, time, meta, title)] this run's official rows
    written_rows  this theatre's PERFORMANCES rows as written
    prev_entries  last run's BOXONLY entries of this theatre
    prev_rows     last run's PERFORMANCES rows of this theatre ([show, date, time, hall, …])
    notes         a list the page-wide guard below reports to
    first_run     no BOXONLY was written before (the build does not declare it): a
                  performance is marked only when its play page says so too (meta
                  "boxoffice_confirmed"), never on the stage page's card alone
    The stage guard: a stage whose determined performances read all box office or all
    online this run, any number of them, is not believed when last run's comparable
    rows were a mix or all the other way: a layout change reads one card's signal for
    every card. Its performances count as undetermined (last run's entries kept, a note
    written). A stage is keyed on something stable (skeptic, 2026-10-29: a reworded
    heading must not escape the guard): meta "stage_page" (the theatre's own stage page
    number) when present, else meta "hall" (an unknown stage, hall None, counts as one).
    Its comparable rows are last run's rows of the very performances it lists now plus
    last run's rows on its hall; with none, last run's rows of unknown stage for hall
    None, and the theatre's rows as a whole when it had BOXONLY entries last run. Never
    marks a performance without that concrete signal. A performance whose meta
    "boxoffice_confirmed" is True (its play page's own line agrees with the stage card,
    either way) is exempt from the guard: two independent pages agree."""
    from collections import defaultdict
    on = {tuple(r[:3]) for r in written_rows}
    prev = {tuple(e[:3]): list(e[:5]) for e in prev_entries if tuple(e[:3]) in on}
    if status != "official":
        return sorted(prev.values(), key=lambda e: e[:3])
    prev_box = {tuple(e[:3]) for e in prev_entries}

    def flag_of(m):
        m = m or {}
        f = m.get("boxoffice")
        if f is True and first_run and m.get("boxoffice_confirmed") is not True:
            return None
        return f
    def group_of(m):
        m = m or {}
        sp = m.get("stage_page")
        return ("page", sp) if sp is not None else ("hall", m.get("hall") or None)
    by_group, keys_of, halls_of = defaultdict(set), defaultdict(set), defaultdict(set)
    unconfirmed = defaultdict(int)
    for sid, d, t, m, _title in rr_rows:
        if not sid:
            continue
        g = group_of(m)
        keys_of[g].add((sid, d, t))
        halls_of[g].add((m or {}).get("hall") or None)
        flag = flag_of(m)
        if (sid, d, t) in on and flag is not None:
            by_group[g].add(((sid, d, t), flag))
            if (m or {}).get("boxoffice_confirmed") is not True:
                unconfirmed[g] += 1
    distrust = set()
    for g, got in by_group.items():
        flags = {f for _k, f in got}
        if len(flags) != 1 or not unconfirmed[g]:
            # a mix, or every row's play page agrees with its card: nothing to distrust
            continue
        halls = halls_of[g] - {None}
        unknown = g == ("hall", None)
        rows_h = [r for r in prev_rows if tuple(r[:3]) in keys_of[g]
                  or (len(r) > 3 and (r[3] in halls if r[3] else unknown))]
        scope = "stage"
        if not rows_h and unknown:
            rows_h = list(prev_rows)
        if not rows_h and prev_box:
            rows_h, scope = list(prev_rows), "theatre"
        was = {tuple(r[:3]) in prev_box for r in rows_h}
        if was and was != flags:
            distrust.add(g)
            if notes is not None:
                name = g[1] if g[0] == "hall" else f"stage page {g[1]}"
                name = (name or "unknown stage") + (f" ({', '.join(sorted(halls))})" if g[0] == "page" and halls else "")
                # say what the guard did (skeptic, 2026-10-29): rows confirmed by a second
                # page are exempt and believed, never "kept"
                conf = len(got) - unconfirmed[g]
                notes.append(f"box office: {name} reads all {'box office' if True in flags else 'online'} "
                             f"({len(got)} performance(s)) after {'a mix' if len(was) == 2 else 'all the other way'} "
                             f"last run{' (the theatre as a whole)' if scope == 'theatre' else ''}: "
                             f"{unconfirmed[g]} unconfirmed left undetermined, last run's entries kept"
                             + (f"; {conf} confirmed by a second page of the theatre believed" if conf else ""))
    out, decided = {}, set()
    for sid, d, t, m, _title in rr_rows:
        key = (sid, d, t)
        if not sid or key not in on:
            continue
        flag = flag_of(m)
        if group_of(m) in distrust and (m or {}).get("boxoffice_confirmed") is not True:
            # a second page of the theatre's own agrees with the card (the play page's
            # line for it): believed whatever the rest of its stage reads, so the guard
            # never re-confirms its own earlier output (skeptic, 2026-10-29)
            flag = None
        if flag is True:
            out[key] = [sid, d, t, _http_or_none(m.get("boxoffice_alt")), _http_or_none(m.get("boxoffice_page"))]
        if flag is not None:
            decided.add(key)
    for key, e in prev.items():
        if key not in decided and key not in out:
            out[key] = e
    return sorted(out.values(), key=lambda e: e[:3])


def read_boxonly(page, undeclared=()):
    """Last run's BOXONLY entries [[show, date, time, alt, page]] (`undeclared`, [] by
    default, when the build does not declare it: pass None to tell a first run apart)."""
    m = re.search(r"^const BOXONLY\s*=\s*(\[[^\n]*?\]);[ \t]*$", page, re.M)
    if not m:
        return list(undeclared) if undeclared is not None else None
    try:
        v = json.loads(m.group(1))
    except ValueError:
        return []
    return [list(x[:5]) + [None] * (5 - len(x[:5])) for x in v
            if isinstance(x, list) and len(x) >= 3 and all(isinstance(y, str) for y in x[:3])] \
        if isinstance(v, list) else []


def write_boxonly(page, entries):
    """Replace `const BOXONLY=[…];` in the SOFIA-DATA block, or insert it on the line
    after `const PRELIM_ROWS=…;` when the build does not declare it yet."""
    lit = json_for_script(sorted(entries, key=lambda e: e[:3]))
    m = re.search(r"^const BOXONLY\s*=\s*\[[^\n]*?\];[ \t]*$", page, re.M)
    if m:
        return page[:m.start()] + f"const BOXONLY={lit};" + page[m.end():]
    pr = re.search(r"^const PRELIM_ROWS\s*=[^\n]*;[ \t]*$", page, re.M)
    if not pr:
        raise KeyError("PRELIM_ROWS")
    return page[:pr.end()] + f"\nconst BOXONLY={lit};" + page[pr.end():]


def box_office_cinemas(booking):
    """The cinemas whose own (regular) programme sells only at the box office:
    BOOKING[venueId].inPerson (Одеон, G8). Festival screenings there are sold online."""
    return sorted(v for v, b in (booking or {}).items() if isinstance(b, dict) and b.get("inPerson"))


def fest_sale_venues(booking):
    """The cinemas FESTROWS covers: the box-office-only ones (BOOKING inPerson: Одеон, G8)
    and those whose BOOKING says `festival` (the app lists only the festivals' screenings
    there, each sold online by the festival: Euro Cinema, owner 2026-10-29)."""
    return sorted(v for v, b in (booking or {}).items()
                  if isinstance(b, dict) and (b.get("inPerson") or b.get("festival")))


def _fest_sale_url(url):
    """A festival screening's online sale link: its ticket shop or the festival's own
    page (official_festivals.TICKET_HOSTS), never the venue's box-office page."""
    h = _host(url) if isinstance(url, str) and url.startswith(("https://", "http://")) else ""
    return url if h and any(h == t or h.endswith("." + t) for t in OF.TICKET_HOSTS) else None


def box_office_festival_rows(fest_info, screens, rows, venues):
    """FESTROWS: [fid, venue, date, time, festival, url] for each festival screening
    shown at a box-office-only cinema (owner, 2026-10-28: Одеон and G8 sell their
    own programme at the box office, the festivals held there sell online) or at a
    festival cinema (BOOKING festival: Euro Cinema, 2026-10-29). Pure.
    fest_info  merge_festival_rows' info ([festival, fid, venue, date, time] records)
    screens    [(fid, venue, date, time, ticket, film page)] this run's festival rows
    rows       the final SHOWTIMES
    venues     fest_sale_venues(BOOKING)
    url: that screening's own ticket page, else the festival's film page (which lists
    every date with its buy button), else None. A row the venue lists at another time
    than the festival ("contradicted": Одеон 20:00, CineLibri 20:30 the same evening)
    is that festival screening when the venue shows the film exactly once that day."""
    from collections import defaultdict
    venues = set(venues)
    shown = defaultdict(set)
    for r in rows:
        if r[1] in venues:
            shown[(r[0], r[1], r[2])].update(r[3])
    sale = {}
    for fid, v, d, t, ticket, page in screens:
        sale[(fid, v, d, t)] = _fest_sale_url(ticket) or _fest_sale_url(page) or sale.get((fid, v, d, t))
    out = {}
    for k in ("confirmed", "prelim_row", "prelim_date", "listed"):
        for fest, fid, v, d, t in fest_info.get(k, []):
            if v in venues and t in shown.get((fid, v, d), ()):
                out.setdefault((fid, v, d, t), [fid, v, d, t, fest, sale.get((fid, v, d, t))])
    for fest, fid, v, d, t in fest_info.get("contradicted", []):
        if v not in venues:
            continue
        free = [x for x in shown.get((fid, v, d), ()) if (fid, v, d, x) not in out]
        if len(shown.get((fid, v, d), ())) == 1 and len(free) == 1:
            out[(fid, v, d, free[0])] = [fid, v, d, free[0], fest, sale.get((fid, v, d, t))]
    return sorted(out.values(), key=lambda e: e[:4])


# epaygo.bg event pages read per run for the festival screenings at Одеон / G8 (nearest
# first; the rest keep last run's state), one request at least 3 s apart (netfetch.CRAWL_DELAY)
EPAYGO_CAP = 40
EPAYGO_SECONDS = 180
FEST_SALE_STATES = ("onsale", "soldout", "notyet")
_EPAYGO_EVENT = re.compile(r"^https://epaygo\.bg/\d+/?$")
_HHMM = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
_EP_MONTHS = {m: i + 1 for i, m in enumerate(("яну", "фев", "мар", "апр", "май", "юни", "юли",
                                               "авг", "сеп", "окт", "ное", "дек"))}


def _epaygo_when(html):
    """An epaygo.bg event page's own date and start time: ("YYYY-MM-DD", "HH:MM", page
    text, index of "Начален час"), None when the page does not state them."""
    if not html:
        return None
    t = re.sub(r"(?s)<script.*?</script>|<style.*?</style>", " ", html)
    t = re.sub(r"\s+", " ", _html_unescape(re.sub(r"<[^>]+>", " ", t)))
    i = t.find("Начален час")
    if i < 0:
        return None
    dm = None
    for dm in re.finditer(r"\b(\d{1,2}) (яну|фев|мар|апр|май|юни|юли|авг|сеп|окт|ное|дек)[а-я]* (\d{4})\b", t[:i]):
        pass
    tm = re.match(r"Начален час\s*:\s*(\d{1,2}):(\d{2})", t[i:])
    if not dm or not tm:
        return None
    return (f"{dm.group(3)}-{_EP_MONTHS[dm.group(2)]:02d}-{int(dm.group(1)):02d}",
            f"{int(tm.group(1)):02d}:{tm.group(2)}", t, i)


def parse_epaygo_sale(html, date, times):
    """How an epaygo.bg event page says the screening on `date` at one of `times` sells
    (2026-10-29: "Билети … Избери места" on sale; "В момента няма билети в продажба." when
    nothing is offered, which says nothing about why). "soldout" (sold-out wording in the
    tickets block), "notyet" (no tickets on sale, no sold-out wording), "onsale" (a ticket
    type to choose seats for), None when the page is not that screening's (its date or
    start time differs) or says none of these. Never guessed."""
    w = _epaygo_when(html)
    if not w or w[0] != date or w[1] not in times:
        return None
    t, i = w[2], w[3]
    j = t.find("Описание", i)
    box = t[i:j if j > i else i + 800]
    if OF.SOLD_OUT.search(box):
        return "soldout"
    if re.search(r"(?i)няма билети в продажба", box):
        return "notyet"
    if "Избери места" in box or "Избрани билети" in box:
        return "onsale"
    return None


_EPAYGO_PLACE_LD = re.compile(r'"location"\s*:\s*\{\s*"@type"\s*:\s*"Place"\s*,\s*"name"\s*:\s*"((?:[^"\\]|\\.)*)"')
_EPAYGO_PLACE_LABEL = re.compile(r'Място на провеждане</span>\s*<span[^>]*>([^<]+)</span>')


def parse_epaygo_place(html):
    """An epaygo.bg event page's own place name ('Кино "Euro Cinema"', 'Културен център
    G8'): its schema.org location, else the "Място на провеждане" line. None when the
    page names none."""
    if not html:
        return None
    m = _EPAYGO_PLACE_LD.search(html)
    if m:
        try:
            name = json.loads('"' + m.group(1) + '"')
        except ValueError:
            name = m.group(1).replace('\\"', '"')
    else:
        m = _EPAYGO_PLACE_LABEL.search(html)
        name = _html_unescape(m.group(1)) if m else ""
    name = re.sub(r"\s+", " ", name or "").strip()
    return name or None


_EPAYGO_EVENT_LD = re.compile(r'"@type"\s*:\s*"Event"\s*,\s*"name"\s*:\s*"((?:[^"\\\\]|\\\\.)*)"')
_EPAYGO_TITLE_TAG = re.compile(r"(?s)<title>(.*?)</title>")


def parse_epaygo_title(html):
    """An epaygo.bg event page's own title ("ОТЕЧЕСТВО", "40. Киномания: Ана Маняни/Anna"):
    its schema.org Event name, else the <title> before "Купи билети". None when the
    page names none. The film it sells (festival_sale_states checks it against the row's
    film before the link or a sale state is used)."""
    if not html:
        return None
    m = _EPAYGO_EVENT_LD.search(html)
    name = ""
    if m:
        try:
            name = json.loads('"' + m.group(1) + '"')
        except ValueError:
            name = m.group(1).replace('\\"', '"')
    if not name.strip():
        m = _EPAYGO_TITLE_TAG.search(html)
        name = re.split(r"\s+Купи билети", _html_unescape(m.group(1)), maxsplit=1)[0] if m else ""
    name = re.sub(r"\s+", " ", _html_unescape(name or "")).strip()
    return name[:150] or None


def _html_unescape(s):
    import html as _h
    return _h.unescape(s)


def read_festrows(page):
    """Last run's FESTROWS entries ([] when undeclared or unreadable)."""
    m = re.search(r"^const FESTROWS\s*=\s*(\[[^\n]*?\]);[ \t]*$", page, re.M)
    try:
        v = json.loads(m.group(1)) if m else []
    except ValueError:
        return []
    return [x for x in v if isinstance(x, list) and len(x) >= 4] if isinstance(v, list) else []


def festival_sale_states(festrows, soldout, fest_info, prev_rows, today, fetch_text, cap=EPAYGO_CAP, notes=None,
                         titles=None, seller=None):
    """FESTROWS with each upcoming screening's sale state appended (7th field): "soldout"
    when the festival's own page marks it sold out (`soldout`: {(fid, venue, date,
    festival's time)}, a contradicted venue time mapped as box_office_festival_rows maps
    it) or its epaygo.bg page says so, "notyet" when that page has no tickets on sale and
    no sold-out wording, "onsale" when it offers tickets. Otherwise (no epaygo page, a page
    not read, not that screening's, over the cap, a past date) last run's state for that
    very row, else None (the app then offers the festival's link as before). The epaygo
    pages are read nearest first, at most `cap` of them, each URL once.
    An 8th field is the epaygo page's own place name (parse_epaygo_place) when the page
    read is that screening's, else last run's for that very row, else None: the ticket
    shop's word on where the screening is (epaygo_relocations, the gate).
    A 9th field is the day (YYYY-MM-DD) the sale state was read: `today` when this run
    read it (the festival's SOLD OUT mark or the epaygo page), else last run's for that
    very row, None when the state is None. The state is read once per refresh; the
    seller's page shows live availability (the app keeps "Купи билет" for "onsale").
    A 10th field is the epaygo page's own title (parse_epaygo_title) for a row whose url is
    an epaygo.bg event: read this run, else last run's for that very row and link.
    titles  {fid: [the film's titles]} (catalogue bg / en / original, the festival's own
            title). Given (the run passes it), an epaygo page is that row's only when its
            title names the row's film (film_identity.same_film_title; skeptic, 2026-10-29:
            CineLibri's G8 and Euro Cinema films at 19:45 on 4 Nov had their links crossed):
            a page that names another film gives no link, no sale state and no place (noted),
            and a row whose epaygo link has no matching title stored (never read) keeps no
            link and no epaygo state either (the app offers the festival's page). Rows with
            the same date and time are told apart by their film, never by the slot.
    seller  a dict to fill (festival_seller_times reads it): {(fid, date, venue time, url):
            the epaygo page's own start time} for each row whose kept epaygo link was read
            as that screening's (its date, a time the row or the festival gives, its film),
            else last run's seller time for that very link (FESTROWS' 11th field).
    Last run's row is found under the venue's time or, a time corrected to the seller's
    last run (festival_seller_times), under the festival's time for that screening.
    fetch_text(url) -> html | None (the run's polite session)."""
    from collections import defaultdict
    prev = {tuple(r[:4]): (r[6] if len(r) > 6 and r[6] in FEST_SALE_STATES else None) for r in prev_rows}
    prev_place = {tuple(r[:4]): (r[7] if len(r) > 7 and isinstance(r[7], str) and r[7] else None)
                  for r in prev_rows}
    prev_read = {tuple(r[:4]): (r[8] if len(r) > 8 and isinstance(r[8], str)
                                and re.fullmatch(r"\d{4}-\d{2}-\d{2}", r[8]) else None) for r in prev_rows}
    prev_title = {tuple(r[:4]): (r[5], r[9]) for r in prev_rows
                  if len(r) > 9 and isinstance(r[5], str) and isinstance(r[9], str) and r[9]}
    prev_seller = {tuple(r[:4]): (r[5], r[10]) for r in prev_rows
                   if len(r) > 10 and isinstance(r[5], str) and isinstance(r[10], str) and _HHMM.fullmatch(r[10])}

    def names_film(title, fid):
        return titles is None or bool(title and FI.same_film_title(title, (titles or {}).get(fid) or ()))
    per_day = defaultdict(list)
    for r in festrows:
        per_day[tuple(r[:3])].append(r[3])
    marked, alt_t = set(soldout), defaultdict(set)
    for _fest, fid, v, d, tf in (fest_info or {}).get("contradicted", []):
        ts = per_day.get((fid, v, d), [])
        if len(ts) == 1:
            alt_t[(fid, v, d, ts[0])].add(tf)
            if (fid, v, d, tf) in soldout:
                marked.add((fid, v, d, ts[0]))
    prev_keys = set(prev) | set(prev_title) | set(prev_seller)

    def pkey(key):
        # last run's row: under the venue's time, else (its time corrected to the seller's
        # last run) under the festival's time for this screening
        if key in prev_keys:
            return key
        alts = [key[:3] + (t_,) for t_ in sorted(alt_t.get(key, ())) if key[:3] + (t_,) in prev_keys]
        return alts[0] if len(alts) == 1 else key
    cache, asked, out = {}, 0, {}
    for r in sorted(festrows, key=lambda e: (e[2], e[3], e[0], e[1])):
        key = tuple(r[:4])
        pk = pkey(key)
        state, place = prev.get(pk), prev_place.get(pk)
        read = prev_read.get(pk) if state else None
        url = r[5] if len(r) > 5 and isinstance(r[5], str) else ""
        pt = prev_title.get(pk)
        title = pt[1] if pt and url and pt[0].rstrip("/") == url.rstrip("/") and names_film(pt[1], r[0]) else None
        ps = prev_seller.get(pk)
        ep_time = ps[1] if ps and title and ps[0].rstrip("/") == url.rstrip("/") else None
        fest_mark = False
        if r[2] >= today:
            if key in marked:
                state, read, fest_mark = "soldout", today, True
            elif _EPAYGO_EVENT.match(url):
                if url not in cache and asked < cap:
                    asked += 1
                    try:
                        cache[url] = fetch_text(url)
                    except Exception:                  # noqa: BLE001 (keep last run's state)
                        cache[url] = None
                    if cache[url] is None and notes is not None:
                        notes.append(f"epaygo page not read: {url}")
                times = {r[3]} | alt_t.get(key, set())
                w = _epaygo_when(cache.get(url))
                et = parse_epaygo_title(cache.get(url)) if w and w[0] == r[2] and w[1] in times else None
                if w and w[0] == r[2] and w[1] in times and not names_film(et, r[0]):
                    # the festival linked another film's screening at this hour (CineLibri's
                    # G8 / Euro Cinema pair, 4 Nov 19:45): never this row's link or state
                    url, state, place, read, title, ep_time = None, None, None, None, None, None
                    if notes is not None:
                        notes.append(f"{r[0]} {r[1]} {r[2]} {r[3]}: its epaygo page sells {et!r}, "
                                     f"not this film: link dropped")
                elif w and w[0] == r[2] and w[1] in times:
                    got = parse_epaygo_sale(cache.get(url), r[2], times)
                    if got:
                        state, read = got, today
                    place = parse_epaygo_place(cache.get(url)) or place
                    title = et or title
                    ep_time = w[1]
                if w and (w[0] != r[2] or w[1] not in times):
                    # the festival linked another screening's page (CineLibri, 2026-10-29: its
                    # 31 Oct 13:15 row links the 30 Oct 18:15 event): no ticket link for this
                    # one (the app offers the festival's film page), state unknown
                    url, state, place, read, title, ep_time = None, None, None, None, None, None
                    if notes is not None:
                        notes.append(f"{r[0]} {r[2]} {r[3]}: its epaygo page is the {w[0]} {w[1]} screening's")
        if titles is not None and url and _EPAYGO_EVENT.match(url) and not title:
            # an epaygo link whose page was never read as this film's: not attached
            url, place = None, None
            if not fest_mark:
                state, read = None, None
            if notes is not None:
                notes.append(f"{r[0]} {r[1]} {r[2]} {r[3]}: epaygo page not checked against the film, link left out")
        row = list(r[:6]) + [None] * (6 - len(r[:6]))
        if url is None and _EPAYGO_EVENT.match(row[5] or ""):
            row[5] = None
        out[key] = row + [state, place, read if state else None,
                          title if _EPAYGO_EVENT.match(row[5] or "") else None]
        if seller is not None and ep_time and _EPAYGO_EVENT.match(row[5] or ""):
            seller[(row[0], row[2], row[3], row[5])] = ep_time
    return sorted(out.values(), key=lambda e: e[:4])


def epaygo_relocations(festrows, venues, own=None, notes=None):
    """The FESTROWS rows epaygo.bg places at another of `venues` than the one they are
    filed under (owner, 2026-10-29: CineLibri runs G8 and Euro Cinema at the same hour;
    the ticket shop's place decides). Pure.
    festrows  festival_sale_states' rows (8th field: the epaygo page's place name)
    venues    fest_sale_venues(BOOKING): a row moves only between these
    own       {venue: {(fid, date): {times}}}: a time the venue's OWN programme lists
              stays (the venue may run its own screening then); flagged, not moved
    Returns {(fid, venue, date, time): new venue} for the rows to move; a row whose place
    names a venue outside `venues`, or that its venue's own programme lists, is only
    reported in notes."""
    venues, moves = set(venues), {}
    for r in festrows:
        place = r[7] if len(r) > 7 else None
        dst = OF.epaygo_place_venue(place)
        if not dst or dst == r[1]:
            continue
        key = tuple(r[:4])
        if dst not in venues:
            if notes is not None:
                notes.append(f"{'/'.join(key)}: epaygo places it at {place!r} ({dst}), not moved")
            continue
        if r[3] in ((own or {}).get(r[1], {}).get((r[0], r[2])) or ()):
            if notes is not None:
                notes.append(f"{'/'.join(key)}: epaygo places it at {place!r} but {r[1]}'s own "
                             f"programme lists it: kept, without the epaygo link")
            moves[key] = None
            continue
        moves[key] = dst
    return moves


def misplaced_vlinks(vlinks, festrows, titles=None):
    """[((fid, venue), url)] of the VLINKS entries that link an epaygo.bg event FESTROWS
    stores at another venue (its epaygo place, 8th field) or, given titles ({fid:
    [titles]}), for another film (its epaygo title, 10th field). Pure."""
    at = {r[5].rstrip("/"): OF.epaygo_place_venue(r[7]) for r in festrows
          if len(r) > 7 and r[7] and isinstance(r[5], str)}
    named = {r[5].rstrip("/"): r[9] for r in festrows
             if len(r) > 9 and r[9] and isinstance(r[5], str)}
    return sorted((k, u) for k, u in vlinks.items()
                  if isinstance(u, str) and (at.get(u.rstrip("/")) not in (None, k[1])
                                             or (titles is not None and u.rstrip("/") in named
                                                 and not FI.same_film_title(named[u.rstrip("/")],
                                                                            titles.get(k[0]) or ()))))


def apply_epaygo_relocations(moves, festrows, rows, prelim_rows, prelim_from, festival_venues,
                             floor, own=None):
    """Move the screenings epaygo_relocations found to their venue. Pure.
    rows         SHOWTIMES [[fid, venue, date, [times]]]
    prelim_rows  PRELIM_ROWS [[fid, venue, date]]
    prelim_from  {venue: first preliminary date} (updated as merge_festival_rows would:
                 a venue with a programme of its own gets the moved row preliminary per
                 row on a date its programme covers; a festival venue never)
    A move to None keeps the row where it is but drops its epaygo link, sale state and
    place (the other venue's ticket page must not sell it).
    Returns (festrows, rows, prelim_rows, prelim_from, moved [(fid, from, date, time, to)])."""
    from collections import defaultdict
    cells = defaultdict(set)
    for r in rows:
        cells[(r[0], r[1], r[2])].update(r[3])
    pr = {tuple(x) for x in prelim_rows}
    pf = dict(prelim_from)
    out_f, moved = {}, []
    for r in festrows:
        key = tuple(r[:4])
        if key not in moves:
            out_f.setdefault(key, list(r))
            continue
        dst = moves[key]
        fid, src, d, t = key
        if dst is None:
            out_f[key] = list(r[:5]) + [None] * (max(len(r), 9) - 5)
            continue
        cells[(fid, src, d)].discard(t)
        if not cells[(fid, src, d)]:
            pr.discard((fid, src, d))
        cells[(fid, dst, d)].add(t)
        if dst not in festival_venues and t not in ((own or {}).get(dst, {}).get((fid, d)) or ()):
            if not pf.get(dst):
                pf[dst] = floor
            if d < pf[dst]:
                pr.add((fid, dst, d))
        nk = (fid, dst, d, t)
        out_f[nk] = [fid, dst, d, t] + list(r[4:])
        moved.append([fid, src, d, t, dst])
    out_rows = [[f, v, d, sorted(ts)] for (f, v, d), ts in cells.items() if ts]
    out_rows.sort(key=lambda r: (r[1], r[2], r[0]))
    return (sorted(out_f.values(), key=lambda e: e[:4]), out_rows,
            sorted(list(x) for x in pr), pf, moved)


SELLER_GAP_MINUTES = 90


def _hm_minutes(t):
    return int(t[:2]) * 60 + int(t[3:5])


def festival_seller_times(festrows, rows, fest_info, seller=None, max_gap=SELLER_GAP_MINUTES, notes=None):
    """Show the ticket seller's start time for a festival screening (owner, 2026-10-29:
    when the venue's own programme and the seller disagree, the seller's time; Ехото
    между нас at Одеон 29 Oct, venue 20:00, CineLibri and epaygo 20:30). Pure.
    festrows  festival_sale_states' rows, after epaygo_relocations (their venue is final)
    rows      SHOWTIMES [[fid, venue, date, [times]]]
    fest_info merge_festival_rows' info: a "contradicted" record [festival, fid, venue,
              date, festival's time] is the festival's own time for the row
              box_office_festival_rows mapped to the venue's single time that day
    seller    festival_sale_states' {(fid, date, time, url): epaygo start time}
    The seller's time: the epaygo page's "Начален час" when the row keeps that epaygo link
    with its title (the film, checked by festival_sale_states) and its place naming the
    row's venue; else the festival's own day page time. It replaces the venue's time (in
    SHOWTIMES and FESTROWS, the row's link, sale state and the rest kept; never both
    times) only on the same date and at most `max_gap` minutes away; otherwise the venue's
    time stays (noted). Every row gets an 11th field: the seller's verified time, else None.
    Returns (festrows, rows, fixed [[fid, venue, date, venue time, seller time, source]])."""
    from collections import defaultdict
    per_cell = defaultdict(list)
    for r in festrows:
        per_cell[tuple(r[:3])].append(r)
    fest_t = defaultdict(set)
    for fest, fid, v, d, tf in (fest_info or {}).get("contradicted", []):
        fest_t[(fest, fid, v, d)].add(tf)
    cells = defaultdict(set)
    for r in rows:
        cells[(r[0], r[1], r[2])].update(r[3])
    taken = {tuple(r[:4]) for r in festrows}
    out_f, fixed = [], []
    for r in sorted(festrows, key=lambda e: e[:4]):
        r = list(r) + [None] * (10 - len(r))
        r = r[:10]
        fid, v, d, t = r[:4]
        url = r[5] if isinstance(r[5], str) else ""
        ep = (seller or {}).get((fid, d, t, url)) if _EPAYGO_EVENT.match(url) else None
        src_, st = None, None
        if (ep and _HHMM.fullmatch(ep) and r[9]
                and OF.epaygo_place_venue(r[7] if isinstance(r[7], str) else None) == v):
            src_, st = "epaygo", ep
        else:
            tfs = fest_t.get((r[4], fid, v, d), set())
            if len(tfs) == 1 and len(per_cell[(fid, v, d)]) == 1 and len(cells.get((fid, v, d), ())) == 1:
                src_, st = "festival", next(iter(tfs))
            elif not tfs:
                src_, st = "festival", t
        if st and st != t:
            gap = abs(_hm_minutes(st) - _hm_minutes(t))
            if gap > max_gap or (fid, v, d, st) in taken:
                if notes is not None:
                    notes.append(f"{fid} {v} {d}: the seller's time {st} ({src_}) is "
                                 + (f"{gap} min from the venue's {t}" if gap > max_gap else "another row's")
                                 + ", the venue's time kept")
                st = None
            else:
                cells[(fid, v, d)].discard(t)
                cells[(fid, v, d)].add(st)
                taken.discard((fid, v, d, t))
                taken.add((fid, v, d, st))
                fixed.append([fid, v, d, t, st, src_])
                r[3] = st
        out_f.append(r + [st if st and _HHMM.fullmatch(st) else None])
    out_rows = [[f, v, d, sorted(ts)] for (f, v, d), ts in cells.items() if ts]
    order = {(r[0], r[1], r[2]): i for i, r in enumerate(rows)}
    out_rows.sort(key=lambda r: order.get((r[0], r[1], r[2]), len(order)))
    return sorted(out_f, key=lambda e: e[:4]), out_rows, fixed


def write_festrows(page, entries):
    """Replace `const FESTROWS=[…];` in the SOFIA-DATA block, or insert it on the line
    after `const BOXONLY=…;` (else `const PRELIM_ROWS=…;`) when not declared yet."""
    lit = json_for_script(sorted(entries, key=lambda e: e[:4]))
    m = re.search(r"^const FESTROWS\s*=\s*\[[^\n]*?\];[ \t]*$", page, re.M)
    if m:
        return page[:m.start()] + f"const FESTROWS={lit};" + page[m.end():]
    pr = (re.search(r"^const BOXONLY\s*=[^\n]*;[ \t]*$", page, re.M)
          or re.search(r"^const PRELIM_ROWS\s*=[^\n]*;[ \t]*$", page, re.M))
    if not pr:
        raise KeyError("PRELIM_ROWS")
    return page[:pr.end()] + f"\nconst FESTROWS={lit};" + page[pr.end():]


def write_agglinks(page, agglinks):
    """Replace `const AGGLINKS={…};` in the SOFIA-DATA block with the given dict.
    agglinks: {key: domain} where key is a show id or "filmId|venueId" and domain
    is "theatre.art.bg" or "programata.bg"."""
    lit = json_for_script(agglinks, sort_keys=True)
    m = re.search(r"^const AGGLINKS\s*=\s*\{[^\n]*?\};[ \t]*$", page, re.M)
    if m:
        return page[:m.start()] + f"const AGGLINKS={lit};" + page[m.end():]
    pr = re.search(r"^const PRELIM_ROWS\s*=[^\n]*;[ \t]*$", page, re.M)
    if not pr:
        raise KeyError("PRELIM_ROWS")
    return page[:pr.end()] + f"\nconst AGGLINKS={lit};" + page[pr.end():]


def read_prelim_rows(page):
    """[(fid, venue, date)] the page marks preliminary per row ([] when undeclared)."""
    m = re.search(r"^const PRELIM_ROWS\s*=\s*(\[[^\n]*?\]);[ \t]*$", page, re.M)
    if not m:
        return []
    try:
        v = json.loads(m.group(1))
    except ValueError:
        return []
    return [tuple(x) for x in v if isinstance(x, list) and len(x) == 3] if isinstance(v, list) else []


def write_showattr(page, showattr_obj):
    """Replace `const SHOWATTR={…};` in the SOFIA-DATA block, or insert it on
    the line after `const PRELIM_ROWS=…;` when the build does not declare it yet."""
    lit = json_for_script(showattr_obj, sort_keys=True)
    m = re.search(r"^const SHOWATTR\s*=\s*\{[^\n]*?\};[ \t]*$", page, re.M)
    if m:
        return page[:m.start()] + f"const SHOWATTR={lit};" + page[m.end():]
    pr = re.search(r"^const PRELIM_ROWS\s*=[^\n]*;[ \t]*$", page, re.M)
    if not pr:
        raise KeyError("PRELIM_ROWS")
    return page[:pr.end()] + f"\nconst SHOWATTR={lit};" + page[pr.end():]


def write_premieres(page, premieres_obj):
    """Replace `const PREMIERES={…};` in the SOFIA-DATA block, or insert it on
    the line after `const VLINKS=…;` when the build does not declare it yet."""
    lit = json_for_script(premieres_obj, sort_keys=True)
    m = re.search(r"^const PREMIERES\s*=\s*\{[^\n]*?\};[ \t]*$", page, re.M)
    if m:
        return page[:m.start()] + f"const PREMIERES={lit};" + page[m.end():]
    vl = re.search(r"^const VLINKS\s*=[^\n]*;[ \t]*$", page, re.M)
    if not vl:
        raise KeyError("VLINKS")
    return page[:vl.start()] + f"const PREMIERES={lit};\n" + page[vl.start():]


def festival_marks(fest_info, rows, names):
    """FESTMARK: per festival, its short names and the films its own programme
    lists among the rows shown, so the app can mark their cards and sheets and
    find them by the festival's name (owner, 2026-10-15).
    fest_info  merge_festival_rows' info: records [festival, fid, venue, date, time]
    rows       the SHOWTIMES written: [[fid, venue, date, [times]]]
    names      {festival: "Синелибри / CineLibri"} (official_festivals.NAMES)
    A festival screening counts when its row stands: added by the festival
    (confirmed, preliminary per row or by date) or listed by the venue itself at
    the festival's time. One the venue contradicts is not shown and counts for
    nothing; a festival with no row shown is left out."""
    shown = defaultdict(set)
    for r in rows:
        shown[(r[0], r[1], r[2])].update(r[3])
    films = defaultdict(set)
    for key in ("confirmed", "prelim_row", "prelim_date", "listed"):
        for fest, fid, v, d, t in (fest_info or {}).get(key, ()):
            if t in shown.get((fid, v, d), ()):
                films[fest].add(fid)
    out = {}
    for fest in sorted(films):
        bg, _, en = (names.get(fest) or fest).partition(" / ")
        bg = bg.strip() or fest
        out[fest] = {"bg": bg, "en": en.strip() or bg, "films": sorted(films[fest]), "shows": []}
    return out


def write_festmark(page, festmark):
    """Replace `const FESTMARK={…};` in the SOFIA-DATA block, or insert it on the
    line before `const VLINKS=…;` when the build does not declare it yet."""
    lit = json_for_script(festmark, sort_keys=True)
    m = re.search(r"^const FESTMARK\s*=\s*\{[^\n]*?\};[ \t]*$", page, re.M)
    if m:
        return page[:m.start()] + f"const FESTMARK={lit};" + page[m.end():]
    vl = re.search(r"^const VLINKS\s*=[^\n]*;[ \t]*$", page, re.M)
    if not vl:
        raise KeyError("VLINKS")
    return page[:vl.start()] + f"const FESTMARK={lit};\n" + page[vl.start():]


def previous_official_stats():
    try:
        rep = json.loads(BUILD_REPORT.read_text(encoding="utf-8"))
        return rep.get("official") or {}
    except (OSError, ValueError):
        return {}


def festival_rows_out(rows):
    """Festival rows as build_report.json keeps them: one "fid|venue|date|time"
    string per row (a list per row would cost six lines each at indent=2)."""
    return ["|".join(r) for r in sorted(set(map(tuple, rows)))]


def festival_rows_in(rows):
    """Back from festival_rows_out (a [fid, venue, date, time] list is read too)."""
    out = []
    for r in rows or []:
        x = r.split("|") if isinstance(r, str) else r
        if isinstance(x, (list, tuple)) and len(x) == 4 and all(isinstance(v, str) for v in x):
            out.append(tuple(x))
    return out


def previous_festivals():
    """Last run's festival state (build_report.json "festivals", carried there by
    refresh_all.py): per festival its covered days and its rows at app venues."""
    try:
        rep = json.loads(BUILD_REPORT.read_text(encoding="utf-8"))
        v = rep.get("festivals") or {}
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def implausible_drop(prev, cur, min_rate=3, min_days=1):
    """A source that worked last run and now yields a fraction of its usual
    screenings per covered day has broken half-way (markup drift) — stop the
    scrape rather than publish a thinned programme. Returns a reason or None.
    min_rate: the per-day level below which a programme is too small to judge
    (3 for a cinema; a theatre plays one to five times a day, so 1).
    min_days: the coverage below which a rate means nothing (a theatre read on
    a month's last day may cover that day alone, dark; 7 for a theatre)."""
    if not prev or prev.get("status") != "official" or not cur or cur.get("status") != "official":
        return None
    pr, pd_ = prev.get("screenings") or 0, prev.get("days") or 0
    cr, cd = cur.get("screenings") or 0, cur.get("days") or 0
    if pr < 20 or not pd_ or not cd or cd < min_days:
        return None
    before, now = pr / pd_, cr / cd
    if before >= min_rate and now < 0.25 * before:
        return (f"{now:.1f} screenings/day now vs {before:.1f} last run "
                f"({cr} over {cd} day(s) vs {pr} over {pd_})")
    return None


def _pos_int(v):
    try:
        n = int(str(v).strip()[:4])
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def minted_genres(meta):
    """Genres the source printed, in the app's vocabulary (unknown words dropped)."""
    out = [g for g in (meta.get("genres") or []) if isinstance(g, str)]
    txt = ", ".join(meta.get("genres_text") or [])
    if txt:
        try:
            from fetch_film_info import map_genres
            out += map_genres(txt)
        except Exception:
            pass
    seen = []
    for g in out:
        if g not in seen:
            seen.append(g)
    return seen


def minted_film_record(title, venue, meta, taken):
    """A minimal, source-faithful film record for a title no identity rule can
    place: the title as published, the venue, a placeholder gradient and only what
    the source itself printed (runtime, year, original title, genres; a festival
    page's country). Nothing is invented. `taken` (a set of ids) gets the new id."""
    meta = meta or {}
    title = FI.strip_rerun(title)              # "Дюн Ре-релийз" is a card for "Дюн"
    base = safe_base(slugify(title), "film", title)
    cand, i = base, 2
    while cand in taken:
        cand, i = f"{base}-{i}", i + 1
    taken.add(cand)
    rec = {"id": cand, "bg": title, "en": "", "genres": minted_genres(meta),
           "g": grad_for(cand), "source": venue}
    rt, yr = _pos_int(meta.get("runtime")), _pos_int(meta.get("year"))
    if rt and 20 <= rt <= 400:
        rec["runtime"] = rt
    if yr and 1890 <= yr <= 2100:
        rec["year"] = yr
    ot = (meta.get("original_title") or "").strip()
    if ot and FI.key(ot) != FI.key(title):
        rec["originalTitle"] = ot
    ct = meta.get("country")                     # a festival page prints it
    if isinstance(ct, str) and ct.strip():
        rec["country"] = ct.strip()
    return rec


def print_official_table(report):
    if not report:
        return
    print(f"\n  {'venue':12s} {'status':11s} {'covered':23s} {'official':>8s} {'written':>7s} "
          f"{'prelim':>6s} {'discard':>7s} {'minted':>6s}  PRELIM_FROM")
    for vid, r in report.items():
        cov = f"{r['covered'][0]}..{r['covered'][1]}" if r.get("covered") else "—"
        print(f"  {vid:12s} {r['status']:11s} {cov:23s} {r['screenings']:>8d} "
              f"{r['written_screenings']:>7d} {r['prelim_screenings']:>6d} "
              f"{r['discarded_aggregator']:>7d} {len(r['minted']):>6d}  {r.get('prelim_from') or '—'}"
              + (f"   ! {r['error']}" if r.get("error") and r["status"] != "none" else ""))


def print_festival_table(report):
    if not report:
        return
    print(f"\n  {'festival':10s} {'status':13s} {'covered':23s} {'films':>5s} {'minted':>6s} "
          f"{'Sofia':>5s} {'conf':>4s} {'p-row':>5s} {'p-date':>6s} {'listed':>6s} {'contra':>6s}  unknown venues")
    for fest, r in report.items():
        cov = "..".join(r.get("covered") or []) or "—"
        print(f"  {fest:10s} {r['status'] or '?':13s} {cov:23s} {r.get('films', 0):>5d} "
              f"{len(r.get('minted') or []):>6d} {r.get('sofia_screenings', 0):>5d} "
              f"{r.get('confirmed', 0):>4d} {r.get('prelim_row', 0):>5d} {r.get('prelim_date', 0):>6d} "
              f"{r.get('listed', 0):>6d} {len(r.get('contradicted') or []):>6d}  "
              + ", ".join(f"{k} ({v})" for k, v in (r.get("unknown_venues") or {}).items())
              + (f"   ! {r['error']}" if r.get("error") else ""))
        for c in r.get("contradicted") or []:
            print(f"      contradicted by the venue's own programme: {c}")
        for u in r.get("unsure") or []:
            print(f"      unsure match: {u['title']!r} -> {u['film']} [{u['rule']}] {u['detail']}")
        for c in r.get("clash") or []:
            print(f"      added where the venue lists another film at that time: {c}")


def print_venue_table(stats):
    if not stats:
        return
    print(f"\n  {'venue':14s} {'fetched':>7s} {'days':>5s} {'rows':>6s} {'matched':>8s}  note")
    for vid, st in stats.items():
        if not st.get("fetched"):
            note = "page never arrived"
        elif not st.get("rows"):
            note = "page parsed, no dated showtimes found — markup changed?"
        elif not st.get("matched", 1):
            note = "showtimes found but no title matched the catalogue"
        else:
            note = ""
        print(f"  {vid:14s} {'yes' if st.get('fetched') else 'no':>7s} "
              f"{st.get('dates', 0):>5d} {st.get('rows', 0):>6d} "
              f"{st.get('matched', 0):>8d}  {note}")


# --- per-venue self-checks, the rolling window, the run's health (P1A) ---------
# Time each source may take (netfetch deadlines): one slow venue can no longer
# eat the step's 30 minutes; a venue that runs out is unreachable this run.
CINEMA_VENUE_SECONDS = 300      # one cinema's own programme, every day page of it
THEATRE_VENUE_SECONDS = 180     # one theatre's own programme
ART_AGGREGATOR_SECONDS = 420    # theatre.art.bg, every day of the window
AGG_VENUE_SECONDS = 90          # one programata.bg cinema page
UPGRADE_SECONDS = 180           # the VLINKS ticket-page upgrade
# One festival programme (official_festivals.py), inside the run's budget. CineLibri
# honours robots.txt's Crawl-delay: 10 — about 29 requests (the programme, one page
# per remaining festival day, two REST calls for film pages and one for images),
# ~330 s on 2026-10-12; the read ends early, coverage with it, when time runs out.
FESTIVAL_SECONDS = 420


def cinema_venue_problems(status, rows, want, covered, prev_stat, stub, floor, end, known):
    """Why one cinema's merged rows may not be published ([] = they may).
    want: {(fid, date, time)} of its own programme; covered: [from, to] it
    vouches for; stub: {"status", "screenings", "days"} for implausible_drop."""
    out = []
    if status == "official" and covered:
        cf, ct = covered
        w = {x for x in want if cf <= x[1] <= ct}
        got = {(r[0], r[2], t) for r in rows if cf <= r[2] <= ct for t in r[3]}
        if w != got:
            out.append(f"written rows differ from its own programme inside {cf}..{ct} "
                       f"({len(got - w)} extra, {len(w - got)} missing)")
        why = implausible_drop(prev_stat, stub)
        if why:
            out.append(f"implausibly few rows — {why}")
    if any(not (floor <= r[2] <= end) for r in rows):
        out.append("a row outside today..window end")
    unknown = sorted({r[0] for r in rows} - set(known))
    if unknown:
        out.append(f"showtimes for unknown film ids: {', '.join(unknown[:5])}")
    return out


def theatre_venue_problems(venue, status, rows, want, covered, prev_stat, stub, floor, end, shows):
    """The same for one theatre's PERFORMANCES rows; shows: the ShowIndex."""
    out = []
    if status == "official" and covered:
        cf, ct = covered
        w = {x for x in want if cf <= x[1] <= ct}
        got = {(r[0], r[1], r[2]) for r in rows if cf <= r[1] <= ct}
        if w != got:
            out.append(f"written performances differ from its own programme inside {cf}..{ct} "
                       f"({len(got - w)} extra, {len(w - got)} missing)")
        why = implausible_drop(prev_stat, stub, min_rate=1, min_days=7)
        if why:
            out.append(f"implausibly few performances — {why}")
    if any(not (floor <= r[1] <= end) for r in rows):
        out.append("a performance outside today..window end")
    ids = {r[0] for r in rows}
    unknown = sorted(ids - set(shows.shows))
    if unknown:
        out.append(f"performances for unknown show ids: {', '.join(unknown[:5])}")
    elsewhere = sorted(i for i in ids - set(unknown) if shows.theatre_of(i) != venue)
    if elsewhere:
        out.append(f"performances of another theatre's shows: {', '.join(elsewhere[:5])}")
    unmerged = sorted(i for i in ids if shows.canonical(i) != i)
    if unmerged:
        out.append(f"performances still filed under a merged-away show: {', '.join(unmerged[:5])}")
    if any(not performance_row_ok(r, venue) for r in rows):
        out.append("a performance row is not [show, date, HH:MM, hall, price]")
    return out


def official_perf_rows(venue, resolved_rows):
    """merge_theatre_venue's official rows from resolve_theatre_rows' [(show, date,
    time, meta, title)]: (show, date, time, hall, price), plus meta "sale" as a 6th
    field for a SALE_THEATRES venue when it is one of SALE_STATES."""
    out = []
    for sid, d, t, m, _title in resolved_rows:
        r = (sid, d, t, m.get("hall"), theatre_price(m.get("price")))
        out.append(r + (m["sale"],) if venue in SALE_THEATRES and m.get("sale") in SALE_STATES else r)
    return out


def kept_perf_rows(old_performances, venue, shows):
    """Last run's PERFORMANCES rows of one theatre, as merge_theatre_venue's prev_rows:
    [show (canonical), date, time, hall, price] — never a 6th column, so a kept row
    carries no stale sale state (DESIGN_SPEC §2.1.5)."""
    return [[shows.canonical(r[0])] + list(r[1:5]) for r in old_performances
            if shows.theatre_of(r[0]) == venue]


def performance_row_ok(r, venue):
    """[show, date, HH:MM, hall, price], plus a 6th column only for a SALE_THEATRES
    venue and only a SALE_STATES value."""
    if not re.fullmatch(r"\d\d:\d\d", (r[2] if len(r) > 2 else None) or ""):
        return False
    return len(r) == 5 or (len(r) == 6 and venue in SALE_THEATRES and r[5] in SALE_STATES)


def upcoming_counts(showtimes, performances, theatre_of, floor):
    """{venue: upcoming listings}: screenings (times) per cinema, performances per theatre."""
    out = defaultdict(int)
    for r in showtimes:
        if len(r) > 3 and r[2] >= floor:
            out[r[1]] += len(r[3])
    for r in performances:
        if len(r) > 1 and r[1] >= floor:
            out[theatre_of(r[0])] += 1
    return out


def run_flags(secondary, th_official, venue_report):
    """Health entries a person should look at beyond each venue's status: a
    reseller's listing shown in place of a theatre's own programme
    (preliminary), a next month left unjudged for want of known days before it
    (no stage memory yet), ticket-list times off the 5-minute grid (shown as
    listed but marked preliminary), and aggregator times that disagree with an unreachable venue's
    kept rows (the kept rows are shown)."""
    out = []
    for v, sec in secondary.items():
        out.append({"level": "warning", "venue": v,
                    "message": f"own programme not read: its listing on {sec['source']} (a reseller) fills in, "
                               f"all PRELIMINARY ({len(sec['rows'])} upcoming performance(s) on its own halls)"})
    for v, res in th_official.items():
        short = [n for n in res.get("notes") or [] if "known day(s) before it" in n]
        if short:
            out.append({"level": "warning", "venue": v,
                        "message": f"next month not judged, its rows stay preliminary: {short[0]} "
                                   "(the stage memory in official_state.json is missing or broken)"})
        odd = OT.off_grid_ticket_times(res)
        if odd:
            out.append({"level": "warning", "venue": v,
                        "message": "ticket-list time(s) off the 5-minute grid, shown as preliminary; check by "
                                   "hand: " + "; ".join(f"{d} {tm} {t}" for d, tm, t in odd[:8])})
    for vid, r in venue_report.items():
        if r.get("kept_conflicts"):
            out.append({"level": "warning", "venue": vid,
                        "message": "the aggregator lists other times than the kept rows (the kept rows are "
                                   "shown): " + "; ".join(f"{c[0]} {c[1]} kept {c[2]}, aggregator {c[3]}"
                                                         for c in r["kept_conflicts"][:6])})
    return out


def festival_flags(fest_report):
    """health.json entries for the festival programmes themselves: one not read
    this run (its rows kept, preliminary at cinemas anyway), gone stale (rows
    removed) or refused as blocked."""
    out = []
    for fest, r in (fest_report or {}).items():
        st = r.get("status")
        why = r.get("error") or "not read"
        if st == "kept-previous":
            out.append({"level": "warning", "venue": fest,
                        "message": f"festival programme not read ({why}); last run's rows kept "
                                   f"(festival venues preliminary; removed after {VS.KEEP_DAYS} days)"})
        elif st == "expired":
            out.append({"level": "warning", "venue": fest,
                        "message": f"festival programme not read for over {VS.KEEP_DAYS} days ({why}); "
                                   f"its rows removed"})
        elif st == "unreachable":
            out.append({"level": "warning", "venue": fest,
                        "message": f"festival programme not read ({why}); nothing kept"})
        for url, _host_, b in (r.get("blocked") or [])[:1]:
            out.append({"level": "error", "venue": fest, "message": f"blocked from this network: {b} at {url}"})
    return out


def run_health(venue_report, venue_ids, counts_now, counts_prev, blocked, selfcheck, policy,
               agg, art_read, problems=(), flags=()):
    """health.json for this run (venue_state.health_entries), written at once.
    venue_ids: [(venue, "cinema"|"theatre")] — every venue the app lists, so one
    with no source that empties is reported too. Returns the entries."""
    venues = []
    for vid, kind in venue_ids:
        r = venue_report.get(vid) or {"status": "no source", "source": "kept rows only"}
        agg_name = "theatre.art.bg" if kind == "theatre" else "programata.bg"
        agg_read = bool(art_read) if kind == "theatre" else bool((agg.get(vid) or {}).get("fetched"))
        venues.append({"venue": vid, "kind": kind, "status": r.get("status"), "source": r.get("source"),
                       "error": r.get("error"), "now": counts_now.get(vid, 0),
                       "prev": counts_prev.get(vid, 0), "blocked": blocked.get(vid),
                       "selfcheck": selfcheck.get(vid), "policy": policy.get(vid),
                       "agg_read": agg_read, "agg_name": agg_name})
    extra = [{"level": "error", "venue": "*", "message": f"scrape aborted, nothing published: {p}"}
             for p in problems] + list(flags)
    for name in ("programata.bg", "theatre.art.bg"):           # the aggregators
        for url, _host_, why in (blocked.get(name) or [])[:1]:
            extra.append({"level": "error", "venue": name,
                          "message": f"blocked from this network: {why} at {url}"})
    if not art_read:
        extra.append({"level": "warning", "venue": "theatre.art.bg",
                      "message": "aggregator not read this run — previous preliminary rows kept"})
    down = sorted(v for v, a in agg.items() if not a.get("fetched"))
    if down:
        extra.append({"level": "warning", "venue": "programata.bg",
                      "message": f"aggregator not read this run ({len(down)} cinema page(s))"})
    # Cinemas with an official source whose programata page was fetched but returned
    # 0 rows — markup may have changed or the cinema is no longer listed.
    no_agg_rows = sorted(
        v for v, a in agg.items()
        if a.get("fetched") and not a.get("rows")
        and (venue_report.get(v) or {}).get("status") in ("official", "unreachable")
    )
    for v in no_agg_rows:
        extra.append({"level": "warning", "venue": v,
                      "message": "programata.bg page fetched but returned 0 rows — "
                                 "cinema no longer listed there, or markup changed"})
    entries = VS.health_entries(venues, extra)
    VS.write_health(HEALTH, entries)
    n_err = sum(1 for e in entries if e["level"] == "error")
    print(f"health: {n_err} error(s), {len(entries) - n_err} warning(s) -> {HEALTH.name}")
    for e in entries:
        if e["level"] == "error":
            print(f"  ✗ {e['venue']}: {e['message'][:160]}")
    return entries


def save_run_state(state, venue_report, agg, art_read, today, stamp, th_official=None):
    """official_state.json: the outcome of this run for every venue with a
    source (venue_state.record_read), and what each theatre read from its own
    programme listed (venue_state.record_seen, the stage memory the
    completeness rule judges a next month against). Written only with index.html."""
    for vid, r in venue_report.items():
        kind = r.get("kind", "cinema")
        if (vid in OS.OFFICIAL) if kind == "cinema" else (vid in OT.FETCHERS):
            VS.record_read(state, vid, r.get("status") == "official", today,
                           covered_to=(r.get("covered") or [None, None])[1], error=r.get("error"))
            if kind == "theatre" and vid in (th_official or {}) and r.get("status") == "official":
                res = th_official[vid]
                VS.record_seen(state, vid, [(x[1], x[2], OT.stage_of(x)) for x in res["rows"] + res["extra_rows"]],
                               today, until=(r.get("covered") or [None, None])[1])
        elif r.get("status") == "none":
            read = bool(art_read) if kind == "theatre" else bool((agg.get(vid) or {}).get("fetched"))
            VS.record_read(state, vid, read, today, error="aggregator not read",
                           source="theatre.art.bg" if kind == "theatre" else "programata.bg")
    VS.prune_seen(state, today)
    VS.prune_halls(state, today)
    VS.save_state(OFFICIAL_STATE, state, stamp)


def write_snapshot(page, w_from, w_to, generated):
    """SNAPSHOT.window = {from: w_from, to: w_to} and SNAPSHOT.generated (this
    run, ISO date-time in Europe/Sofia; the publish gate checks its age).
    The rolling window (CODE-01): `to` advances with `from` on every run."""
    m = re.search(r"^const SNAPSHOT\s*=\s*(\{.*\});[ \t]*$", page, re.M)
    snap = None
    if m:
        try:
            snap = json.loads(m.group(1))
        except ValueError:
            snap = None
    if isinstance(snap, dict) and isinstance(snap.get("window"), dict):
        new = {}
        for k, v in snap.items():
            if k == "generated":
                continue
            new[k] = v
            if k == "window":
                new[k] = {**v, "from": w_from, "to": w_to}
                new["generated"] = generated
        lit = json_for_script(new)
        return page[:m.start(1)] + lit + page[m.end(1):]
    wm = re.search(r'("?window"?\s*:\s*\{\s*"?from"?\s*:\s*")\d{4}-\d\d-\d\d'
                   r'("\s*,\s*"?to"?\s*:\s*")\d{4}-\d\d-\d\d("\s*\})', page)
    if not wm:
        raise KeyError("SNAPSHOT.window")
    rest = page[wm.end():]
    rest = re.sub(r'^\s*,\s*"?generated"?\s*:\s*"[^"]*"', "", rest, count=1)
    return (page[:wm.start()] + wm.group(1) + w_from + wm.group(2) + w_to + wm.group(3)
            + f',"generated":"{generated}"' + rest)


def diagnose(session, window, index, stats, floor, end):
    """Probe every cinema source — each venue's own programme and the
    aggregator — and say exactly where each one breaks down. Writes nothing."""
    print("\n=== diagnose: official cinema programmes ===")
    errors = {}
    for vid in CINEMA_ORDER:
        if vid not in OS.OFFICIAL:
            print(f"  {vid:12s} no official source — {OS.NO_OFFICIAL.get(vid, '')}")
            continue
        res = OS.fetch_official(vid, session, floor, end, errors)
        if res is None:
            print(f"  {vid:12s} BROKEN — {errors.get(vid)}")
            continue
        inside = [r for r in res.rows if res.covers(r[1]) and r[1] >= floor]
        unmatched = sorted({t for t, _d, _t, m in inside
                            if not index.resolve(t, vid, identity_meta(m))[0]})
        print(f"  {vid:12s} {res.covered_from}..{res.covered_to}  {len(inside):4d} screenings  "
              f"{len(unmatched)} new title(s)  [{res.source}]")
        if unmatched:
            print("               new: " + ", ".join(unmatched[:8]))
    print("\n=== diagnose: aggregator (programata.bg) ===")
    for vid in AGGREGATOR_VENUES:
        rows = scrape_programata_venue(vid, session, window, stats)
        stats[vid]["matched"] = sum(1 for title, *_ in rows if index.resolve(title, vid, fuzzy=False)[0])
    print_venue_table(stats)
    session.print_report()
    print("\nNothing was written. Re-run without --diagnose to apply a refresh.")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--html", default=str(DEFAULT_HTML))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--diagnose", action="store_true",
                    help="probe every cinema source and report fetch / days / rows / "
                         "title matches per venue, then stop. Writes nothing.")
    ap.add_argument("--budget", type=int, default=1500,
                    help="seconds of network time before the run gives up gracefully, "
                         "so one dead host cannot stall the weekly job (default 1500)")
    ap.add_argument("--festival-budget", type=int, default=FESTIVAL_SECONDS,
                    help="seconds one festival programme may take (official_festivals.py; "
                         f"CineLibri asks for 10 s between requests; default {FESTIVAL_SECONDS}), "
                         "inside the run's --budget")
    ap.add_argument("--no-festivals", action="store_true",
                    help="skip the festival programmes: keep last run's festival rows")
    args = ap.parse_args()
    html_path = pathlib.Path(args.html)

    src = html_path.read_text(encoding="utf-8")

    win_m = re.search(r'"?window"?\s*:\s*\{\s*"?from"?\s*:\s*"(\d{4}-\d\d-\d\d)"\s*,\s*"?to"?\s*:\s*"(\d{4}-\d\d-\d\d)"', src)
    if not win_m:
        sys.exit("could not find the snapshot window in " + str(html_path))
    # The rolling window (CODE-01): today in Sofia .. today + the horizon, from
    # the one shared rule (listing_window.py) — never the page's stored window,
    # which only records the previous run's. floor = today guarantees past dates
    # can neither leak in from a parsed page nor be resurrected from stale rows.
    floor, end = LW.listing_window()
    today_iso = floor
    window = LW.window_days()
    print(f"window {floor} .. {end} ({len(window)} days; the page had "
          f"{win_m.group(1)} .. {win_m.group(2)})")

    st_s, st_e, st_lit = extract_array(src, "SHOWTIMES")
    pf_s, pf_e, pf_lit = extract_array(src, "PERFORMANCES")
    old_showtimes = js_rows(st_lit)
    old_performances = js_rows(pf_lit)

    # Match scraped titles ONLY against the real catalogues (FILMS / SHOWS), never
    # against the taste-quiz seed arrays (TASTE_FILMS / TASTE_SHOWS) elsewhere on
    # the page. Those carry ids like s-hamlet that are not real catalogue entries;
    # scanning the whole source picked them up, so a scraped "Хамлет"/"Чайка" was
    # matched to a show that does not exist and minted an orphan performance.
    def _array_src(name):
        try:
            _, _, lit = extract_array(src, name)
            return lit
        except (KeyError, ValueError):
            return ""
    films_src = _array_src("FILMS")
    title_to_id = {}
    for m in re.finditer(r'\{\s*"?id"?\s*:\s*"([^"]+)"\s*,\s*"?bg"?\s*:\s*"([^"]+)"\s*,\s*"?en"?\s*:\s*"([^"]+)"', films_src):
        fid, bg, en = m.groups()
        title_to_id[norm(bg)] = fid
        title_to_id[norm(en)] = fid
    # The show catalogue the theatre identity rules resolve against — SHOWS as
    # built plus every show minted by earlier runs (theatre_shows.json, keep-
    # previous, so a returning production keeps its id and inject_shows.py never
    # duplicates it). Matching is theatre-scoped (show_identity.py).
    try:
        show_catalogue = json.loads(_array_src("SHOWS") or "[]")
    except ValueError:
        show_catalogue = js_rows(_array_src("SHOWS") or "[]")
    theatre_shows = {}
    if THEATRE_SHOWS.exists():
        try:
            theatre_shows = json.loads(THEATRE_SHOWS.read_text(encoding="utf-8"))
        except Exception:
            theatre_shows = {}
    _have_shows = {s.get("id") for s in show_catalogue}
    show_index = SI.ShowIndex(show_catalogue + [r for k, r in theatre_shows.items() if k not in _have_shows],
                              minted_ids=set(theatre_shows))
    existing_show_ids = set(show_index.shows) | set(theatre_shows)
    minted_show_log = []                     # [sid, theatre, title, official url]

    def mint_show(title, venue, url=None, meta=None):
        """A minimal, source-faithful record for a production no rule can place:
        the title as the theatre publishes it (decorations removed), the theatre
        and a stable placeholder gradient. No invented author, director, cast,
        genres, synopsis or duration — the UI guards for each being absent. The
        official page becomes its LINKS entry (set by the caller). meta: the
        English title and genres the source itself prints (operasofia.bg's English
        calendar and icon classes), used as given."""
        base = safe_base(slugify(title), "show", title)
        cand, i = base, 2
        while cand in existing_show_ids:
            cand, i = f"{base}-{i}", i + 1
        existing_show_ids.add(cand)
        meta = meta or {}
        rec = {"id": cand, "title": title, "titleEn": meta.get("title_en") or "",
               "theatre": venue, "author": "", "director": "",
               "cast": "", "genres": list(meta.get("genres") or []), "g": grad_for(cand),
               "duration": None, "synBg": "", "synEn": "",
               "source": venue}
        if meta.get("source_id"):
            rec["source_id"] = str(meta["source_id"])   # theatre_shows.json only (not a SHOW_FIELDS key)
        theatre_shows[cand] = rec
        show_index.add(rec, minted=True)
        minted_show_log.append([cand, venue, title, url])
        return cand

    # Which cinemas are arthouse/independent — only these synthesise films for
    # uncatalogued titles (a multiplex title we don't recognise is a data error,
    # not a new arthouse film). Read straight from the CINEMAS array.
    independent_venues = set()
    cinema_kind = {}
    try:
        _, _, cin_lit = extract_array(src, "CINEMAS")
        for c in js_rows(cin_lit):
            cinema_kind[c.get("id")] = c.get("kind")
        independent_venues = {vid for vid, k in cinema_kind.items() if k == "independent"}
    except (KeyError, ValueError):
        pass

    # Previously minted arthouse films (keep-previous). Seed the title->id map from
    # them so a returning film keeps its id — its showtimes stay on one card across
    # refreshes — and so inject_films.py never duplicates it in FILMS.
    cinema_films = {}
    if CINEMA_FILMS.exists():
        try:
            cinema_films = json.loads(CINEMA_FILMS.read_text(encoding="utf-8"))
        except Exception:
            cinema_films = {}
    # Minted records merged into the film they duplicate (film_merges.json). A
    # merge a human vetoed (film_aliases.json "distinct") is undone: the record
    # comes back. A merged-away id stays spoken for, so it is never minted again.
    film_merges, _restored = FI.undo_distinct(FI.load_merges())
    for rec in _restored:
        cinema_films.setdefault(rec["id"], rec)
        print(f"film merge undone (film_aliases.json 'distinct'): {rec['id']} is its own film again")
    for fid in film_merges:
        cinema_films.pop(fid, None)
    for fid, rec in cinema_films.items():
        if rec.get("bg"):
            title_to_id.setdefault(norm(rec["bg"]), fid)
        if rec.get("en"):
            title_to_id.setdefault(norm(rec["en"]), fid)

    # Every id already spoken for (catalogue + minted), so a new id never collides.
    existing_film_ids = set(title_to_id.values()) | set(cinema_films.keys()) | set(film_merges)
    try:
        _, _, films_lit = extract_array(src, "FILMS")
        existing_film_ids.update(re.findall(r'"id"\s*:\s*"([^"]+)"', films_lit))
    except (KeyError, ValueError):
        pass

    # The film catalogue the identity rules resolve against: FILMS as built,
    # plus every film minted by earlier runs (keep-previous).
    try:
        _, _, films_lit2 = extract_array(src, "FILMS")
        catalogue = json.loads(films_lit2)
    except (KeyError, ValueError):
        catalogue = []
    _have = {f.get("id") for f in catalogue}
    index = FI.FilmIndex(catalogue + [r for k, r in cinema_films.items() if k not in _have],
                         minted_ids=set(cinema_films))
    index.apply_merges(film_merges)
    minted_log = []                          # [fid, venue, title, how]

    def mint_film(title, venue, meta=None):
        """A minimal, source-faithful record for a film no rule can place
        (minted_film_record); kept in cinema_films.json and the identity index."""
        meta = meta or {}
        rec = minted_film_record(title, venue, meta, existing_film_ids)
        cand = rec["id"]
        cinema_films[cand] = rec
        index.add(rec, minted=True)
        minted_log.append([cand, venue, title, meta.get("url") or meta.get("booking")])
        return cand

    # Per-title deep-links (film/show id -> detail URL). Seeded from the previous
    # LINKS array so a source we can't reach this week keeps its links.
    links = {}
    try:
        _, _, links_lit = extract_array(src, "LINKS")
        for pair in js_rows(links_lit):
            if isinstance(pair, list) and len(pair) == 2:
                links[pair[0]] = pair[1]
    except (KeyError, ValueError):
        pass

    # Per-(film, venue) ticket links. Seeded from the previous VLINKS array
    # so a venue we cannot reach this week keeps its deep-ticket links.
    # Key: (film_id, venue_id), value: ticket URL.
    vlinks = {}
    try:
        _, _, vl_lit = extract_array(src, "VLINKS")
        for row in js_rows(vl_lit):
            if isinstance(row, list) and len(row) == 3:
                vlinks[(row[0], row[1])] = row[2]
    except (KeyError, ValueError):
        pass
    # Per-(film, venue) per-time show attributes (language version + format).
    # Seeded from previous SHOWATTR so an unreachable venue keeps its labels.
    # Key: "fid|vid"; value: {"YYYY-MM-DD HH:MM": "dub,3d"}.
    old_showattr = read_const_obj(src, "SHOWATTR")

    # Duplicate film records (film_identity.detect_duplicates): a minted record
    # that is a film the app already lists under another title — Cine Grand's
    # "НЕУДОБНАТА ИСТИНА" beside the "Хроники за неудобната истина – …" seven
    # other cinemas list — is merged into it before any title is resolved, so
    # this run files every row under the film kept. Evidence: last run's rows,
    # the venues' film pages (LINKS / VLINKS), film_info.json, tmdb_films.json.
    new_merges = FI.detect_duplicates(
        index.films, index.minted, old_showtimes,
        list(links.items()) + [(f, u) for (f, _v), u in vlinks.items()],
        _read_json(FILM_INFO), _read_json(TMDB_FILMS), index.distinct, merged=index.merged,
        multi_hall={v for v, k in cinema_kind.items() if k == "multiplex"})
    for m in new_merges:
        rec = dict(cinema_films.get(m["drop"]) or index.films.get(m["drop"]) or {"id": m["drop"]})
        film_merges[m["drop"]] = {"into": m["into"], "rule": m["rule"], "reason": m["reason"],
                                  "since": today_iso, "record": rec}
        cinema_films.pop(m["drop"], None)
        print(f"film merged: {m['drop']} -> {m['into']} ({m['rule']}: {m['reason']})")
    index.apply_merges(film_merges)
    film_redirect = FI.film_redirects(film_merges)
    # A card keeps no re-run note ("ДЮН: ЧАСТ ВТОРА (ПОВТОРЕНИЕ)" was kept over the
    # "Дюн: Част втора" merged into it): it shows the best spelling among its own
    # title and the titles merged into it that key alike (choose_display).
    for fid, rec in cinema_films.items():
        bg = rec.get("bg") or ""
        if not FI.rerun_marker(bg):
            continue
        variants = [bg] + [(m.get("record") or {}).get("bg") for d, m in film_merges.items()
                           if film_redirect.get(d) == fid]
        variants = [t for t in variants if t and FI.key(t) == FI.key(bg)]
        nice = choose_display(variants)
        if nice and FI.key(nice) == FI.key(bg) and nice != bg:
            print(f"film title: {fid} {bg!r} -> {nice!r} (re-run note dropped)")
            rec["bg"] = nice
    # last run's rows, links and labels of a merged-away film belong to the film kept
    if film_redirect:
        old_showtimes = FI.remap_scraped("SHOWTIMES", old_showtimes, film_redirect)
        old_showattr = FI.remap_scraped("SHOWATTR", old_showattr, film_redirect)
        links = dict(FI.remap_scraped("LINKS", [[k, v] for k, v in links.items()], film_redirect))
        vlinks = {(f, v): u for f, v, u in
                  FI.remap_scraped("VLINKS", [[f, v, u] for (f, v), u in vlinks.items()], film_redirect)}
    fresh_showattr = {}   # collected this run: {(fid, vid): {datetime_key: attr_str}}
    # Track which (fid, venue) pairs were seen on programata pages so we can
    # prefer a programata link for LINKS (richest film-info page) while still
    # storing venue-specific ticket links in vlinks.
    programata_links = {}   # fid -> programata film-page URL

    session = Fetcher(budget_seconds=args.budget)
    venue_stats = {}

    if args.diagnose:
        return diagnose(session, window, index, venue_stats, floor, end)
    diff = Diff()

    cinema_ids = list(cinema_kind) or list(CINEMA_ORDER)
    old_prelim = read_prelim_from(src)
    old_boxonly = read_boxonly(src, None)
    box_first_run = old_boxonly is None            # no BOXONLY yet: play pages must agree
    old_boxonly = old_boxonly or []
    boxonly = []
    prev_stats = previous_official_stats()
    # per venue: the last successful read (official_state.json), what its fetch
    # was refused as (401/403/429/challenge), a self-check it failed this run
    state = VS.load_state(OFFICIAL_STATE)
    blocked, selfcheck, policy = {}, {}, {}

    def kept(v):
        if v not in policy:
            policy[v] = VS.kept_policy(state["venues"].get(v), today_iso, old_prelim.get(v))
        return policy[v]

    # 1) the aggregator. Read for every venue it carries: its rows feed the
    #    preliminary days after a venue's own programme ends, a venue whose own
    #    source fails, and the disagreement log inside official coverage.
    agg, n_agg0 = {}, len(session.log)
    for vid in AGGREGATOR_VENUES:
        url = CINEMA_SOURCES.get(vid)
        if not url:
            continue
        print(f"aggregator {vid}")
        with session.deadline(AGG_VENUE_SECONDS):
            rows = scrape_programata_venue(vid, session, window, venue_stats)
        agg[vid] = {"fetched": bool(venue_stats.get(vid, {}).get("fetched")), "rows": rows}

    blocked["programata.bg"] = session.blocked_since(n_agg0)

    def strict(title, v):
        return index.resolve(title, v, fuzzy=False)[0]


    agg_strict = defaultdict(set)
    for vid, a in agg.items():
        for title, _, d, times, link in a["rows"]:
            fid = strict(title, vid)
            for t in times:
                if fid:
                    agg_strict[(vid, d, t)].add(fid)

    # 2) each venue's own programme
    official, official_errors = {}, {}
    for vid in CINEMA_ORDER:
        if vid not in OS.OFFICIAL or vid not in cinema_ids:
            continue
        print(f"official {vid}")
        n0 = len(session.log)
        with session.deadline(CINEMA_VENUE_SECONDS):
            res = OS.fetch_official(vid, session, floor, end, official_errors)
        blocked[vid] = session.blocked_since(n0)
        if res is None:
            print(f"  ! {vid}: {official_errors.get(vid)} — previous rows kept")
        else:
            # only rows the app can show: a weekly page also lists days already past
            res.rows = [r for r in res.rows if floor <= r[1] <= end]
            official[vid] = res
    # Titles that fit two or more films with nothing to decide between them
    # (FilmIndex.resolve: "ambiguous"): shown under no film, minted as none, and
    # listed in health.json for a person to decide (ambiguous_flags).
    held_films = []
    try:
        resolved, minted_official, held_v = resolve_official_rows(index, official, agg_strict, mint_film)
        held_films += held_v
    except Exception as e:                         # isolate: resolve venue by venue
        print(f"  ! resolving official titles crashed ({type(e).__name__}: {e}) — venue by venue")
        resolved, minted_official = {}, []
        for vid in list(official):
            try:
                got, minted_v, held_v = resolve_official_rows(index, {vid: official[vid]}, agg_strict, mint_film)
                resolved.update(got)
                minted_official += minted_v
                held_films += held_v
            except Exception as e2:
                official_errors[vid] = f"title resolution crashed: {type(e2).__name__}: {e2}"
                official.pop(vid)
    for h in held_films:
        print(f"  ? {h['venue']}: {h['title']!r} fits {', '.join(h['candidates'])} and nothing decides — "
              f"{len(h['slots'])} screening(s) held back")

    filled = fill_minted_facts(cinema_films, resolved)
    if filled:
        print(f"minted films given their runtime/year from the venues' programmes: {', '.join(filled[:8])}"
              + (" …" if len(filled) > 8 else ""))

    # official film pages: the info link (LINKS fallback) and the per-venue link
    fresh_vlinks = {}
    for vid, items in resolved.items():
        for fid, d, t, meta, title in items:
            url = meta.get("url")
            if url and "programata.bg" not in _host(url):
                links.setdefault(fid, url)
            # the per-venue page: Lumière's ticket shop, Cine Grand's film page for
            # THAT cinema (cinema_slug), Cineland's film page; else the info page
            tick = meta.get("booking") if vid == "lumiere" else meta.get("vlink")
            cand = tick if allowed_vlink(vid, tick) else url
            if allowed_vlink(vid, cand) and (fid, vid) not in fresh_vlinks:
                fresh_vlinks[(fid, vid)] = cand
    vlinks.update(fresh_vlinks)

    # 3) merge, venue by venue
    held_kept = {}                                 # (title, venue) -> aggregator rows held the same way

    def resolve_kept(v):
        def place(title, d, times, link):
            return place_kept(index, v, title, [(v, d, t) for t in times], link,
                              independent_venues, mint_film, held_kept)
        return place

    new_showtimes, seen_venues, venue_report = [], set(), {}
    prelim = {k: v for k, v in old_prelim.items() if k not in cinema_ids}
    for vid in cinema_ids:
        prev_rows = [r for r in old_showtimes if r[1] == vid]
        a = agg.get(vid, {"fetched": False, "rows": []})
        for title, _, d, times, link in a["rows"]:
            fid = strict(title, vid)
            if fid and link and "programata.bg" in _host(link):
                programata_links[fid] = link       # richest synopsis page for LINKS
        agg_rows = [(strict(t, vid), t, d, times, link) for t, _, d, times, link in a["rows"]]
        if vid in venue_stats:
            venue_stats[vid]["matched"] = sum(1 for r in agg_rows if r[0])
        res = official.get(vid)
        if res is not None:
            status, cov = "official", (res.covered_from, res.covered_to)
            orows = [(fid, d, t) for fid, d, t, _m, _t in resolved.get(vid, [])]
            source = res.source
            # Collect SHOWATTR entries for this venue's live rows
            for fid, d, t, meta, _title in resolved.get(vid, []):
                attr = OS._mk_showattr(meta) if meta else None
                if attr:
                    key = (fid, vid)
                    fresh_showattr.setdefault(key, {})[f"{d} {t}"] = attr
        elif vid in OS.OFFICIAL:
            status, cov, orows = "unreachable", None, []
            source = "previous run kept as preliminary — official source failed"
            diff.stale.append(vid)
        elif vid in agg:
            status, cov, orows = "none", None, []
            source = "programata.bg (no public official programme)"
            if not a["fetched"]:
                diff.unreachable.append(vid)
        else:
            new_showtimes += [r for r in prev_rows if floor <= r[2] <= end]
            if old_prelim.get(vid):                # kept rows keep their marking; the
                prelim[vid] = old_prelim[vid]      # festival merge below may reset it
            continue                               # no source at all (casa-libri, ndk1)
        # one venue, isolated (CODE-02): a merge that crashes or fails its
        # self-check is merged again as unreachable — this venue only
        pol, cf_ct = kept(vid), ([max(cov[0], floor), min(cov[1], end)] if cov else None)
        stub = {"status": status, "screenings": sum(1 for _f, d, _t in orows if cf_ct and cf_ct[0] <= d <= cf_ct[1]),
                "days": ((dt.date.fromisoformat(cf_ct[1]) - dt.date.fromisoformat(cf_ct[0])).days + 1) if cf_ct else 0}
        mk = dict(prev_rows=prev_rows, prev_prelim=old_prelim.get(vid), floor=floor, end=end,
                  resolve_kept=resolve_kept(vid), confirmed_to=pol["confirmed_to"], expired=pol["expired"])
        rows, pf, info, failed = VS.run_isolated(
            lambda: merge_cinema_venue(vid, status, orows, cov, agg_rows, a["fetched"], **mk),
            lambda: merge_cinema_venue(vid, "unreachable", [], None, agg_rows, a["fetched"], **mk),
            lambda out: cinema_venue_problems(status, out[0], set(orows), cf_ct, prev_stats.get(vid),
                                              stub, floor, end, index.films))
        if failed:
            print(f"  ! {vid}: {failed[0]} — this venue alone keeps its previous rows, preliminary")
            selfcheck[vid] = failed
            official.pop(vid, None)
            status, cov, orows, cf_ct = "unreachable", None, [], None
            source = "previous run kept — self-check failed"
            diff.stale.append(vid)
            rows = [r for r in rows if r[0] in index.films and floor <= r[2] <= end]
        new_showtimes += rows
        prelim[vid] = pf
        if status != "unreachable":
            seen_venues.add(vid)
        venue_report[vid] = {
            "status": status, "source": source, "covered": cf_ct,
            "days": ((dt.date.fromisoformat(cf_ct[1]) - dt.date.fromisoformat(cf_ct[0])).days + 1) if cf_ct else 0,
            "screenings": sum(1 for _f, d, _t in orows if cf_ct and cf_ct[0] <= d <= cf_ct[1]),
            "rows": len(rows), "written_screenings": sum(len(r[3]) for r in rows),
            "prelim_from": pf, "prelim_screenings": info["prelim_rows"],
            "discarded_aggregator": len(info["discarded"]),
            "discarded_examples": info["discarded"][:12],
            "official_not_in_aggregator": info["added"],
            "unplaced_aggregator": info["unplaced"][:12],
            "minted": sorted({m[0] for m in minted_log if m[1] == vid}),
            "error": (failed[0] if failed else official_errors.get(vid)),
            "notes": (res.notes if res else []),
            "kept_rows": info.get("kept"), "kept_policy": pol if status == "unreachable" else None,
            "kept_conflicts": (info.get("conflicts") or [])[:24],
            "blocked": [list(b) for b in blocked.get(vid) or []]}

    # 3b) festival programmes (official_festivals.py). Official at the venues with
    #     no programme of their own (FESTIVAL_VENUES); at every other cinema a
    #     screening the venue does not list is shown preliminary — per row on a
    #     date its programme covers (PRELIM_ROWS), by date after it. Last run's
    #     festival state comes from build_report.json (refresh_all.py carries it),
    #     so a festival whose site is down keeps its rows.
    prev_prelim_rows = read_prelim_rows(src)
    if film_redirect:
        prev_prelim_rows = [tuple(r) for r in FI.remap_scraped("PRELIM_ROWS", [list(r) for r in prev_prelim_rows],
                                                              film_redirect)]
    prev_fest = {} if args.no_festivals else previous_festivals()
    # What each cinema's OWN programme lists this run. A cinema whose source
    # failed (venue_state: all its previous rows kept, preliminary from today) has
    # nothing here: its kept rows neither list nor contradict a festival screening,
    # and the festival merge removes none of them (kept_venues).
    own = {}                                       # venue -> {(fid, date): {times}}
    for vid in cinema_ids:
        if (venue_report.get(vid) or {}).get("status") == "official":
            o = defaultdict(set)
            for fid, d, t, _m, _t in resolved.get(vid, []):
                o[(fid, d)].add(t)
            if o:
                own[vid] = o
    kept_venues = {v for v in cinema_ids if (venue_report.get(v) or {}).get("status") == "unreachable"}
    own_slots = defaultdict(set)
    for vid, o in own.items():
        for (fid, d), ts in o.items():
            for t in ts:
                own_slots[(vid, d, t)].add(fid)
    fest_errors, fest_report, fest_rows, fest_cover, fest_fresh = {}, {}, {}, {}, {}
    fest_screens, fest_films_used, fest_decisions = [], {}, []
    fest_soldout = set()                           # (fid, venue, date, time) the festival marks sold out
    fest_titles = defaultdict(set)                 # fid -> the festivals' own titles for it
    for fest in ([] if args.no_festivals else OF.FESTIVALS):
        print(f"festival {fest}")
        prev = prev_fest.get(fest) or {}
        prev_in = [x for x in festival_rows_in(prev.get("rows"))
                   if floor <= x[2] <= end and x[0] in index.films]
        # the run's own session and budget, one deadline per festival (CODE-03)
        n0, t0 = len(session.log), time.monotonic()
        with session.deadline(args.festival_budget):
            res = OF.read_festival(fest, session, floor, end, fest_errors)
        took = round(time.monotonic() - t0, 1)
        n_req = sum(1 for e in session.log[n0:] if e["outcome"] != "skipped")
        print(f"  {fest}: {n_req} request(s) in {took} s")
        rep = {"status": None, "source": (res or {}).get("source"), "error": fest_errors.get(fest),
               "notes": (res or {}).get("notes", []), "films": 0, "sofia_screenings": 0,
               "unknown_venues": (res or {}).get("unknown_venues", {}),
               "outside_sofia": (res or {}).get("outside_sofia", {}),
               "requests": n_req, "seconds": took,
               "blocked": [list(b) for b in session.blocked_since(n0)][:3],
               "last_ok": prev.get("last_ok"), "failing_since": prev.get("failing_since")}
        rows_f = None
        if res is not None:
            films = {f["title_bg"]: f for f in res["films"] if f.get("title_bg")}
            slots = defaultdict(list)
            for title, d, t, vname, _ticket in res["screenings"]:
                kind, vid = OF.venue_id(fest, vname)
                if kind == "app" and vid in cinema_ids:
                    slots[title].append((vid, d, t))
                elif kind == "app":
                    rep["unknown_venues"][f"{vname} ({vid} is not in CINEMAS)"] = \
                        rep["unknown_venues"].get(f"{vname} ({vid} is not in CINEMAS)", 0) + 1
            n_now = sum(len(v) for v in slots.values())
            why = None
            if prev_in and not n_now:
                why = f"0 screenings at app venues now vs {len(prev_in)} last run"
            elif len(prev_in) >= 20 and n_now < 0.25 * len(prev_in):
                why = f"{n_now} screenings at app venues now vs {len(prev_in)} last run"
            if why:
                rep["error"] = f"implausibly thin programme ({why}) — last run's rows kept"
                print(f"  ! {fest}: {rep['error']}")
            else:
                n_mint = len(minted_log)
                title_fid, decisions = resolve_festival_films(index, films, slots, own_slots,
                                                              mint_film, fest)
                fest_decisions += decisions
                rows_f = []
                sold_now = {tuple(x[:4]) for x in res.get("soldout") or []}
                for title, d, t, vname, ticket in res["screenings"]:
                    kind, vid = OF.venue_id(fest, vname)
                    if kind != "app" or vid not in cinema_ids:
                        continue
                    fid = title_fid.get(title)
                    if not fid:                    # fits two films, nothing decides: held back
                        continue                   # (health.json asks a person), never guessed
                    fest_titles[fid].add(title)
                    rows_f.append((fid, vid, d, t))
                    if (title, d, t, vname) in sold_now:
                        fest_soldout.add((fid, vid, d, t))
                    page = (films.get(title) or {}).get("url")
                    fest_screens.append((fid, vid, d, t, ticket, page))
                    fest_films_used.setdefault(fid, (films.get(title) or {}, fest))
                for m in minted_log[n_mint:]:
                    m.append(fest)                 # [fid, venue, title, url, festival]
                # a read that ended early (budget, a day page down) keeps last run's
                # rows for the festival days it did not reach — not vouched for this
                # run, so a festival venue holding them turns preliminary (below)
                ct_now = res["covered_to"]
                tail = [x for x in prev_in if ct_now and x[2] > ct_now] if prev.get("covered") else []
                cov = [res["covered_from"], res["covered_to"]] if res["covered_from"] else None
                if tail and cov and (prev.get("covered") or [None, None])[1]:
                    cov[1] = max(cov[1], prev["covered"][1])
                rep.update(status="official", covered=cov,
                           films=len(res["films"]), sofia_screenings=len(res["screenings"]),
                           films_at_app_venues=len(slots),
                           matched=sum(1 for x in decisions if x["rule"] not in ("minted", "ambiguous")),
                           minted=sorted({x["film"] for x in decisions if x["rule"] == "minted"}),
                           kept_tail=len(tail), last_ok=today_iso, failing_since=None)
                fest_rows[fest] = rows_f + tail
                fest_fresh[fest] = {(r[0], r[1], r[2]) for r in rows_f}
                fest_cover[fest] = tuple(cov) if cov else None
        if rows_f is None:
            # the owner's stale rule, festival-wide: last run's rows are kept until
            # the festival has gone unread for more than venue_state.KEEP_DAYS days
            since = prev.get("last_ok") or prev.get("failing_since") or today_iso
            age = (dt.date.fromisoformat(today_iso) - dt.date.fromisoformat(since)).days
            rep["failing_since"] = prev.get("failing_since") or today_iso
            if prev.get("rows") is not None and age <= VS.KEEP_DAYS:
                rep.update(status="kept-previous", covered=prev.get("covered"))
                fest_rows[fest] = prev_in
                fest_cover[fest] = tuple(prev["covered"]) if prev.get("covered") else None
                print(f"  ! {fest}: {fest_errors.get(fest) or rep['error']} — last run's rows kept "
                      f"(not read for {age} day(s))")
            elif prev.get("rows") is not None:
                rep.update(status="expired", covered=None)
                fest_rows[fest] = []                # its previous rows leave (merge step 1)
                print(f"  ! {fest}: {fest_errors.get(fest) or rep['error']} — not read for {age} days: "
                      f"its rows are removed")
            else:
                rep["status"] = "unreachable"
                print(f"  ! {fest}: {fest_errors.get(fest)} — nothing to keep; earlier rows left as they are")
        fest_report[fest] = rep
    prev_fest_rows = {f: festival_rows_in(p.get("rows")) for f, p in prev_fest.items()}
    # only the festival venues the page lists: a page built before a new venue
    # reached src/data.html has no CINEMAS entry for it, and a PRELIM_FROM for an
    # unknown venue fails the gate (its rows were left out above, and reported)
    new_showtimes, prelim, prelim_rows, fest_info = merge_festival_rows(
        new_showtimes, prelim, own, fest_rows, fest_cover, prev_fest_rows,
        prev_prelim_rows, floor, end, kept_venues=kept_venues,
        festival_venues=tuple(v for v in FESTIVAL_VENUES if v in cinema_ids))
    shown = {tuple(x[1:]) for k_ in ("confirmed", "prelim_row", "prelim_date") for x in fest_info[k_]}
    shown_screens = [(fid, v, d, tk, pg) for fid, v, d, t, tk, pg in fest_screens if (fid, v, d, t) in shown]
    for k, url in festival_ticket_links(shown_screens, fresh_vlinks, new_showtimes).items():
        vlinks[k] = url                            # festival pages never go into LINKS:
                                                   # fetch_tmdb fetches LINKS pages
    for fest, rep in fest_report.items():
        for key_ in ("confirmed", "prelim_row", "prelim_date", "listed"):
            rep[key_] = sum(1 for x in fest_info[key_] if x[0] == fest)
        rep["contradicted"] = [x[1:] for x in fest_info["contradicted"] if x[0] == fest]
        rep["clash"] = [x[1:] for x in fest_info["clash"] if x[0] == fest]
        by_venue = defaultdict(lambda: defaultdict(int))
        for key_ in ("confirmed", "prelim_row", "prelim_date", "listed", "contradicted"):
            for x in fest_info[key_]:
                if x[0] == fest:
                    by_venue[x[2]][key_] += 1
        rep["by_venue"] = {v: dict(c_) for v, c_ in sorted(by_venue.items())}
        rep["rows"] = festival_rows_out(fest_rows.get(fest) or [])
        rep["unsure"] = [x for x in fest_decisions if x["festival"] == fest and x["unsure"]]
    # Festival venues have no programme of their own: the festivals are their
    # official source, and the owner's stale rule applies to them like to any
    # venue (venue_state.py). A row there that no festival vouched for THIS run —
    # its festival could not be read, or was read only in part — makes the venue
    # preliminary at once (PRELIM_FROM = today); such rows go once the venue has
    # had no successful festival read for more than KEEP_DAYS days. Its
    # official_state.json entry (source "festival") records the reads and
    # health.json warns. A cinema's own state is never touched here.
    spans = [c for c in fest_cover.values() if c]
    for v in FESTIVAL_VENUES:
        if v not in cinema_ids:
            continue
        new_showtimes, oc = festival_venue_outcome(
            v, new_showtimes, fest_fresh, fest_report, fest_rows, prev_fest_rows,
            lambda v=v: kept(v), floor)            # the policy reads the state before this run
        pol, why, status_v, kept_v = oc["policy"], oc["why"], oc["status"], oc["kept"]
        if status_v == "unreachable":
            prelim[v] = oc["prelim_from"]
            VS.record_read(state, v, False, today_iso, error=why, source="festival")
        elif oc["ok"]:
            vouched = [fest_cover[f] for f, keys in fest_fresh.items()
                       if fest_cover.get(f) and any(k[1] == v for k in keys)]
            VS.record_read(state, v, True, today_iso, source="festival",
                           covered_to=max(c[1] for c in vouched) if vouched else None)
            seen_venues.add(v)
        vrows = [r for r in new_showtimes if r[1] == v]
        venue_report[v] = {
            "status": status_v, "source": "festival programmes ("
            + ", ".join(f for f, r in fest_report.items() if r["status"] not in ("unreachable", "expired")) + ")",
            "covered": [min(a for a, b in spans), max(b for a, b in spans)] if spans else None,
            "days": 0, "screenings": sum(1 for x in fest_info["confirmed"] if x[2] == v),
            "rows": len(vrows), "written_screenings": sum(len(r[3]) for r in vrows),
            "prelim_from": prelim.get(v),
            "prelim_screenings": sum(len(r[3]) for r in vrows) if status_v == "unreachable" else 0,
            "discarded_aggregator": 0, "discarded_examples": [], "official_not_in_aggregator": 0,
            "unplaced_aggregator": [], "minted": sorted({m[0] for m in minted_log if m[1] == v}),
            "error": why, "notes": [],
            "kept_rows": (sum(len(r[3]) for r in kept_v) if pol and not pol["expired"] else 0),
            "kept_policy": pol}

    # Minted films that no longer stand for anything: no showtimes this run AND
    # superseded by an alias or a catalogue film (an earlier spelling of a film
    # the app already lists). They are dropped from cinema_films.json, FILMS
    # and LINKS on write; a minted film merely off-screen this week is kept.
    retired_films = superseded_films(cinema_films, index, new_showtimes)

    # 4) theatres — the same rule, theatre by theatre. Each theatre's own
    #    programme (official_theatres.py) is authoritative for the dates it has
    #    published; theatre.art.bg rows inside that range are discarded (each
    #    disagreement logged) and rows after it are kept as PRELIMINARY. A
    #    theatre with no official programme (Ателие 313) keeps its aggregator
    #    rows, all preliminary; one whose source is down keeps last run's rows.
    try:
        _, _, th_lit = extract_array(src, "THEATRES")
        theatre_ids = [t.get("id") for t in js_rows(th_lit) if t.get("id")]
    except (KeyError, ValueError):
        theatre_ids = []
    theatre_ids = theatre_ids or list(THEATRE_ORDER)
    print("theatre aggregator theatre.art.bg")
    art_rows, art_dates, art_other = defaultdict(list), set(), defaultdict(int)
    art_buy = defaultdict(list)          # PLINKS candidates: (title, date, time, kupi-bilet link)
    art_end, n_art0 = time.monotonic() + ART_AGGREGATOR_SECONDS, len(session.log)   # every day page
    for date in window:
        with session.deadline(max(0.0, art_end - time.monotonic())):
            day = scrape_theatre_day(date, session)
        if day is None:
            continue
        art_dates.add(date)
        for title, d, time_, tid, link, hall, page, price, slot_link in day:
            v = THEATRE_ART_IDS.get(tid)
            if v is None:
                art_other[tid or "?"] += 1          # a venue the app does not list
            else:
                art_rows[v].append((title, d, time_, hall, link, page, theatre_price(price)))
                if v in ART_PLINK_THEATRES:         # that listing's own purchase link (PLINKS)
                    art_buy[v].append((title, d, time_, slot_link))
    blocked["theatre.art.bg"] = session.blocked_since(n_art0)
    if not art_dates:
        diff.unreachable.append("theatre.art.bg")
    th_official, secondary, sec_dates = {}, {}, {}
    OT.HISTORY = {v: VS.seen_history(e, today_iso) for v, e in state["venues"].items() if e.get("seen")}
    # last run's box-office-only performances, so a fetcher can check one that turns
    # online on a second page of the theatre's own (OT.salza_box_office)
    OT.BOX_PREV = defaultdict(set)
    for e in old_boxonly:
        OT.BOX_PREV[show_index.theatre_of(show_index.canonical(e[0]))].add((e[1], e[2]))
    # the opera's production facts, read at most weekly (OT.opera_production_pass)
    _ofacts = (state["venues"].get("opera") or {}).get("facts")
    OT.OPERA_FACTS = dict(_ofacts) if isinstance(_ofacts, dict) else {}
    for v in theatre_ids:
        if v not in OT.FETCHERS:
            continue
        print(f"official theatre {v}")
        n0 = len(session.log)
        with session.deadline(THEATRE_VENUE_SECONDS):
            res = OT.fetch_venue(v, session, dt.date.fromisoformat(today_iso))
        blocked[v] = session.blocked_since(n0)
        if res is None:
            print(f"  ! {v}: {OT.LAST_STATUS.get(v)} — previous rows kept")
            if OT.SECONDARY.get(v):
                # a reseller's listing (Куклен's on theatre.art.bg): never the
                # theatre's own programme, so it only fills in, PRELIMINARY — in
                # place of the day pages' rows for it (the theatre's own halls only)
                secondary[v] = OT.SECONDARY[v]
                art_rows[v] = [(t, d, tm, (m or {}).get("hall"), (m or {}).get("url"), (m or {}).get("url"),
                                theatre_price((m or {}).get("price"))) for t, d, tm, m in secondary[v]["rows"]]
                if v in ART_PLINK_THEATRES:
                    art_buy[v] += [(t, d, tm, (m or {}).get("buy")) for t, d, tm, m in secondary[v]["rows"]]
                sec_dates[v] = {r[1] for r in secondary[v]["rows"]}
        else:
            th_official[v] = res
    if OT.OPERA_FACTS_ON and (OT.OPERA_FACTS or "opera" in state["venues"]):
        state["venues"].setdefault("opera", {})["facts"] = OT.OPERA_FACTS
    # A listing one theatre stages at another theatre the app lists is the
    # host's performance; a day a theatre's own list may cut short is covered
    # when theatre.art.bg's verified page for it lists nothing more.
    rehomed = rehome_excluded(th_official)
    for frm, host, title, d, tm, outcome in rehomed:
        print(f"  re-homed {frm} → {host}: {d} {tm} {title} — {outcome}")
    confirmed_days = {}
    for v, res in th_official.items():
        def same_show(a, b, v=v):
            if OT.normalise_show_title(a) == OT.normalise_show_title(b):
                return True
            sa = show_index.resolve(a, v)[0]
            return bool(sa) and sa == show_index.resolve(b, v)[0]
        got = confirm_cut_days(res, art_rows.get(v, []), art_dates, same_show)
        if got:
            confirmed_days[v] = got
    # each SOURCE_ID_KEY production's show, from the source id its minted record keeps
    th_source_ids = {(r.get("theatre"), str(r["source_id"])): k for k, r in theatre_shows.items()
                     if isinstance(r, dict) and r.get("source_id") and r.get("theatre") in SOURCE_ID_KEY}
    try:
        th_resolved, minted_shows = resolve_theatre_rows(show_index, th_official, mint_show, th_source_ids)
    except Exception as e:                         # isolate: resolve theatre by theatre
        print(f"  ! resolving theatre titles crashed ({type(e).__name__}: {e}) — theatre by theatre")
        th_resolved, minted_shows = {}, []
        for v in list(th_official):
            try:
                got, minted_v = resolve_theatre_rows(show_index, {v: th_official[v]}, mint_show, th_source_ids)
                th_resolved.update(got)
                minted_shows += minted_v
            except Exception as e2:
                OT.LAST_STATUS[v] = f"title resolution crashed: {type(e2).__name__}: {e2}"
                th_official.pop(v)
    spellings = defaultdict(list)
    for parts in th_resolved.values():
        for part in ("rows", "extra_rows"):
            for sid, _d, _t, _m, title in parts[part]:
                spellings[sid].append(title)
    retitled = retitle_minted({k: r for k, r in theatre_shows.items() if k not in show_index.merged},
                              spellings)
    for sid, (_old, new) in retitled.items():
        theatre_shows[sid]["title"] = new
        if sid in show_index.shows:
            show_index.shows[sid]["title"] = new
    # the opera's titleEn, genres, subtitle and facts follow its calendar every night
    for sid in refresh_source_shows({k: r for k, r in theatre_shows.items() if k not in show_index.merged},
                                    th_resolved, today_iso):
        if sid in show_index.shows and show_index.shows[sid] is not theatre_shows[sid]:
            show_index.shows[sid].update({k: theatre_shows[sid][k] for k in ("titleEn", "genres")
                                          if k in theatre_shows[sid]})

    # Owner's rule: what a theatre has not published yet is SHOWN, marked
    # preliminary. A theatre.art.bg title in a theatre's preliminary range (after
    # its covered range; the whole window when it has no programme of its own)
    # that matches no show of that theatre is minted like an official title, its
    # theatre.art.bg event page as the link. A theatre whose source is down keeps
    # last run's rows instead, so nothing is minted for it.
    th_links, minted_from_agg = {}, defaultdict(list)
    _new_pages = {}
    _agg_sourced_sids = set()   # sids whose LINKS entry came from theatre.art.bg aggregator
    for v in theatre_ids:
        res = th_official.get(v)
        if res is not None:
            first_day = max(_day_after(min(res["covered_to"], end)), floor)
            excluded_titles = {OT.normalise_show_title(e[0]) for e in res.get("excluded") or []}
        elif v in OT.FETCHERS:
            # its source is down: theatre.art.bg fills in the dates its kept rows
            # do not cover — after the range its own programme last confirmed,
            # never on a kept date (all of the window once the kept rows expired)
            pol = kept(v)
            first_day = (floor if pol["expired"] or not pol["confirmed_to"]
                         else max(_day_after(pol["confirmed_to"]), floor))
            excluded_titles = set()
        else:
            first_day, excluded_titles = floor, set()
        held_days = set() if res is not None or v not in OT.FETCHERS or kept(v)["expired"] else \
            {r[1] for r in old_performances if show_index.theatre_of(r[0]) == v}
        rows_v = [r for r in art_rows.get(v, [])
                  if (r[1] in art_dates or r[1] in sec_dates.get(v, ())) and r[1] not in held_days]
        minted_from_agg[v] = mint_aggregator_titles(show_index, v, rows_v, first_day, end,
                                                    excluded_titles, mint_show)
    _mint_url = {m[0]: m[3] for m in minted_show_log}
    for v, sids in minted_from_agg.items():
        for sid in sids:
            if _mint_url.get(sid):
                th_links[sid] = _mint_url[sid]

    new_performances, seen_theatres = [], set()
    plink_own, plink_art, plink_read = [], [], set()      # PLINKS sources, this run
    # Collect premiere dates per show from official venues only.
    # Format: {"show:<sid>": sorted_list_of_iso_dates}
    # Source: rr rows where m.get("premiere") is True, only for status=="official".
    # Format for cinema films: {"film:<fid>": sorted_list_of_iso_dates}
    # Source: Cinema City releaseDate field (only CC exposes an explicit date;
    # Кино Арена and Cine Grand do not provide an equivalent field).
    premiere_dates: dict = {}
    # Collect Cinema City releaseDate as film premiere signal (P3A item 1b).
    # CC states the Bulgarian national release date per-film. We scope to dates in
    # [today − 6 days, window end] so the rail shows recently-released and upcoming
    # films. The same fid may appear at cc-sofia and cc-paradise; set deduplicates.
    _prem_window_start = (dt.date.fromisoformat(floor) - dt.timedelta(days=6)).isoformat()
    for _ccvid in OS.CC_CINEMAS:
        for fid, _d, _t, meta, _title in resolved.get(_ccvid, []):
            rd = (meta or {}).get("releaseDate") or ""
            if rd and not (meta or {}).get("event") and _prem_window_start <= rd <= end:
                premiere_dates.setdefault(f"film:{fid}", set()).add(rd)
    prev_unknown = sorted({r[0] for r in old_performances if not show_index.theatre_of(r[0])})
    for v in theatre_ids:
        res = th_official.get(v)
        prev = kept_perf_rows(old_performances, v, show_index)
        agg_full = [(show_index.resolve(t, v)[0], t, d, tm, hall, link, page, price)
                    for t, d, tm, hall, link, page, price in art_rows.get(v, [])]
        agg_rows = [(a[0], a[1], a[2], a[3], a[4], a[7]) for a in agg_full]
        rr, excl_keys = th_resolved.get(v, {}), set()
        if res is not None:
            status, cov, source = "official", (res["covered_from"], res["covered_to"]), res["source"]
            orows = official_perf_rows(v, rr.get("rows", []))
            xrows = official_perf_rows(v, rr.get("extra_rows", []))
            # Collect premiere-flagged dates from official rows (status=="official").
            # premiere=True is set by official_theatres.py mkrow when the title
            # contains "премиер" but not "предпремиер".
            # Only dates the run keeps: a source row beyond the covered window
            # (floor..end, clipped to the programme's coverage) never becomes a
            # PERFORMANCES row, so a premiere flag there fails verify's P3A check.
            _pw_lo, _pw_hi = max(res["covered_from"], floor), min(res["covered_to"], end)
            for sid, d, _t, m, _title in rr.get("rows", []):
                if m.get("premiere") and sid and _pw_lo <= d <= _pw_hi:
                    key = f"show:{sid}"
                    premiere_dates.setdefault(key, set()).add(d)
            # Hall carry-over: when this run's rows all lack a hall (ticket-list
            # source), fill in from the last programme read stored in state —
            # exact match on (date+" "+time, showId) only, never inferred.
            if orows and all(r[3] is None for r in orows):
                hall_map = VS.read_halls(state.get("venues", {}).get(v), today_iso)
                if hall_map:
                    orows = [(sid, d, t, hall_map.get((f"{d} {t}", sid)), pr, *more)
                             for sid, d, t, _hall, pr, *more in orows]
                    xrows = [(sid, d, t, hall_map.get((f"{d} {t}", sid)), pr, *more)
                             for sid, d, t, _hall, pr, *more in xrows]
            for t, d, tm, _why in res.get("excluded") or []:
                sid = show_index.resolve(t, v)[0]
                if sid:
                    excl_keys.add((sid, d, tm))
        elif v in OT.FETCHERS:
            status, cov, orows, xrows = "unreachable", None, [], []
            source = "previous run kept as preliminary — official source failed"
            diff.stale.append(v)
        else:
            status, cov, orows, xrows = "none", None, [], []
            source = "theatre.art.bg (no official programme)"
        # one theatre, isolated (CODE-02), as for the cinemas above
        pol, cf_ct = kept(v), ([max(cov[0], floor), min(cov[1], end)] if cov else None)
        stub = {"status": status, "screenings": sum(1 for r in orows if cf_ct and cf_ct[0] <= r[1] <= cf_ct[1]),
                "days": ((dt.date.fromisoformat(cf_ct[1]) - dt.date.fromisoformat(cf_ct[0])).days + 1) if cf_ct else 0}
        mk = dict(prev_rows=prev, prev_prelim=old_prelim.get(v), floor=floor, end=end,
                  confirmed_to=pol["confirmed_to"], expired=pol["expired"])
        dates_v = art_dates | sec_dates.get(v, set())       # (a reseller's dates, when one was read)
        rows, pf, info, failed = VS.run_isolated(
            lambda: merge_theatre_venue(v, status, orows, cov, xrows, agg_rows, dates_v,
                                        excluded_keys=excl_keys, **mk),
            lambda: merge_theatre_venue(v, "unreachable", [], None, [], agg_rows, dates_v, **mk),
            lambda out: theatre_venue_problems(v, status, out[0], {r[:3] for r in orows}, cf_ct,
                                               prev_stats.get(v), stub, floor, end, show_index))
        if failed:
            print(f"  ! {v}: {failed[0]} — this theatre alone keeps its previous rows, preliminary")
            selfcheck[v] = failed
            th_official.pop(v, None)
            res, status, cov, orows, xrows, cf_ct = None, "unreachable", None, [], [], None
            source = "previous run kept as preliminary — self-check failed"
            diff.stale.append(v)
            rows = [r for r in rows if not theatre_venue_problems(v, "unreachable", [r], set(), None,
                                                                  None, None, floor, end, show_index)]
        new_performances += rows
        prelim[v] = pf
        # Off-grid ticket-list times become PRELIMINARY per show-day row.
        # tickets.mlt.bg (and any ticket-list source) gives minutes off the
        # 5-min grid for what is really a matinée at a rounded time (e.g. 12:13
        # for a 12:30 show). The time is published unchanged; the listing is
        # flagged as preliminary so no wrong time is shown as confirmed.
        # If two performances of the same show on the same day exist and only
        # one has an off-grid time, one [showId, v, date] triple covers both —
        # the whole show-day is marked preliminary (conservative; noted here).
        if res is not None:
            odd = OT.off_grid_ticket_times(res)
            if odd:
                # Build a lookup from (date, time, title) -> showId using resolved
                # rows. Title is included so two different shows at the same
                # off-grid date+time are mapped to the right show each.
                dt_to_sid = {}
                for sid, d, t, _m, title in rr.get("rows", []) + rr.get("extra_rows", []):
                    dt_to_sid.setdefault((d, t, title), sid)
                for d, tm, title in odd:
                    sid = dt_to_sid.get((d, tm, title))
                    if sid and floor <= d <= end:
                        prelim_rows.append([sid, v, d])
        if status != "unreachable":
            seen_theatres.add(v)
        # PLINKS: the purchase link each listing this run read prints for its own performance
        if status == "official":
            for sid, d_, t_, m_, _ti in (rr.get("rows", []) + rr.get("extra_rows", [])):
                plink_own.append((sid, d_, t_, m_))
                plink_read.add((sid, d_, t_))
        for t_, d_, tm_, link_ in art_buy.get(v, []):
            sid_ = show_index.resolve(t_, v)[0]
            if sid_:
                plink_art.append((sid_, v, d_, tm_, link_))
                plink_read.add((sid_, d_, tm_))
        # LINKS: the theatre's own page of each show it lists (that of its
        # earliest upcoming performance, never one performance's purchase page);
        # theatre.art.bg's event page for an aggregator-only listing (a theatre with
        # no programme of its own, or a show that falls past official coverage).
        # Shows not listed this run keep theirs.
        on_stage = {r[0] for r in rows}
        _rr_all = (rr.get("rows", []) + rr.get("extra_rows", [])) if rr else []
        th_links, _agg_sids_v = theatre_link_choices(status, rr.get("rows", []) if rr else [],
                                                      rr.get("extra_rows", []) if rr else [],
                                                      agg_full, on_stage, existing=th_links,
                                                      window=(floor, end))
        _agg_sourced_sids.update(_agg_sids_v)
        if status == "official":
            for sid, _d, _t, m, _ in _rr_all:
                if m.get("page") and sid in on_stage and th_links.get(sid) == show_page_of(m):
                    _new_pages[sid] = th_links[sid]
        # BOXONLY: the performances this theatre sells only at its box office
        prev_box = [[show_index.canonical(e[0])] + e[1:] for e in old_boxonly
                    if show_index.theatre_of(show_index.canonical(e[0])) == v]
        prev_th_rows = {v: [[show_index.canonical(r[0])] + list(r[1:4]) for r in old_performances
                            if show_index.theatre_of(show_index.canonical(r[0])) == v]}
        box_notes = []
        box_v = theatre_box_office(status, (rr.get("rows", []) + rr.get("extra_rows", [])) if rr else [],
                                   rows, prev_box, prev_th_rows.get(v, []), box_notes, first_run=box_first_run)
        for n_ in box_notes:
            print(f"  ! {v}: {n_}")
        boxonly += box_v
        cf_ct = [max(cov[0], floor), min(cov[1], end)] if cov else None
        venue_report[v] = {
            "kind": "theatre", "status": status, "source": source, "covered": cf_ct,
            "days": ((dt.date.fromisoformat(cf_ct[1]) - dt.date.fromisoformat(cf_ct[0])).days + 1) if cf_ct else 0,
            "screenings": sum(1 for r in orows if cf_ct and cf_ct[0] <= r[1] <= cf_ct[1]),
            "rows": len(rows), "written_screenings": len(rows),
            "prelim_from": pf, "prelim_screenings": info["prelim_rows"],
            "extra_official": sum(1 for r in xrows if floor <= r[1] <= end),
            "discarded_aggregator": len(info["discarded"]),
            "discarded_examples": info["discarded"][:12], "discarded": info["discarded"],
            "official_not_in_aggregator": info["added"],
            "unplaced_aggregator": info["unplaced"],
            "excluded": [list(e) for e in (res or {}).get("excluded", [])],
            "excluded_blocked": info["excluded_blocked"],
            "minted": sorted({m[0] for m in minted_show_log if m[1] == v}),
            "minted_from_aggregator": minted_from_agg.get(v, []),
            "error": (failed[0] if failed else OT.LAST_STATUS.get(v) if res is None and v in OT.FETCHERS
                      else OT.NO_OFFICIAL_SOURCE.get(v)),
            "notes": (res or {}).get("notes", []),
            "kept_rows": info.get("kept"), "kept_policy": pol if status == "unreachable" else None,
            "kept_conflicts": (info.get("conflicts") or [])[:24],
            "secondary": (secondary.get(v) or {}).get("source"),
            "blocked": [list(b) for b in blocked.get(v) or []],
            "box_office_only": [e[:3] for e in box_v], "box_office_notes": box_notes}
    prev_links = dict(links)
    links.update(th_links)
    # a show page used for the first time is confirmed by GET (never a login form)
    _page_notes = []
    with session.deadline(SHOW_PAGE_SECONDS):
        _n = confirm_show_pages(links, _new_pages, prev_links, session.get, notes=_page_notes)
    if _n or _page_notes:
        print(f"LINKS: {_n} new show page(s) checked, {len(_page_notes)} not confirmed")
        for n_ in _page_notes[:5]:
            print(f"  ! {n_}")
    # no show is linked to one performance's purchase page (per-performance links: later)
    _neutral = neutral_show_links(links, show_index.theatre_of)
    if _neutral:
        print(f"LINKS: {len(_neutral)} show(s) given their theatre's programme page "
              f"(no page of their own, only performance links): {', '.join(_neutral[:6])}")

    # 5) self-check: inside every covered range the written rows must be exactly
    #    the venue's own programme; nothing past-dated; every film/show id known;
    #    and a source that worked last run must not suddenly yield a fraction of it.
    problems = []
    prelim_row_set = {tuple(x) for x in prelim_rows}
    for vid, res in official.items():
        cf, ct = venue_report[vid]["covered"]
        want = {(fid, d, t) for fid, d, t, _m, _t in resolved.get(vid, []) if cf <= d <= ct}
        # a festival screening marked preliminary per row (PRELIM_ROWS) is shown
        # beside the venue's programme, never as part of it
        got = {(r[0], r[2], t) for r in new_showtimes if r[1] == vid and cf <= r[2] <= ct
               and (r[0], vid, r[2]) not in prelim_row_set for t in r[3]}
        if want != got:
            problems.append(f"{vid}: written rows differ from its own programme inside {cf}..{ct} "
                            f"({len(got - want)} extra, {len(want - got)} missing)")
        why = implausible_drop(prev_stats.get(vid), venue_report[vid])
        if why:
            problems.append(f"{vid}: implausibly few rows from {res.source} — {why}")
    if any(r[2] < floor for r in new_showtimes):
        problems.append("a showtime before today survived the merge")
    # PRELIM_ROWS can hold both cinema (film+showtime) and theatre (show+performance) rows.
    # Check each against the right data set.
    _th_id_set = set(theatre_ids)
    st_keys = {(r[0], r[1], r[2]) for r in new_showtimes}
    perf_keys = {(r[0], show_index.theatre_of(r[0]), r[1]) for r in new_performances}
    lost_cin = sorted(x for x in prelim_row_set if x[1] not in _th_id_set and x not in st_keys)
    lost_th = sorted(x for x in prelim_row_set if x[1] in _th_id_set and x not in perf_keys)
    if lost_cin:
        problems.append(f"PRELIM_ROWS names rows SHOWTIMES does not have: {lost_cin[:3]}")
    if lost_th:
        problems.append(f"PRELIM_ROWS names show rows PERFORMANCES does not have: {lost_th[:3]}")
    if any(x[1] in FESTIVAL_VENUES for x in prelim_row_set):
        problems.append("a festival venue's row is marked preliminary per row")
    orphan = sorted({r[0] for r in new_showtimes} - set(index.films))
    if orphan:
        problems.append(f"showtimes for unknown film ids: {', '.join(orphan[:5])}")
    unmerged_f = sorted({r[0] for r in new_showtimes} & set(film_merges))
    if unmerged_f:
        problems.append(f"showtimes still filed under a merged-away film: {', '.join(unmerged_f[:5])}")
    retired_on_screen = sorted({r[0] for r in new_showtimes} & set(retired_films))
    if retired_on_screen:
        problems.append(f"a film about to be retired still has showtimes: {', '.join(retired_on_screen[:5])}")
    for v, res in th_official.items():
        cf, ct = venue_report[v]["covered"]
        want = {(sid, d, t) for sid, d, t, _m, _t in th_resolved[v]["rows"] if cf <= d <= ct}
        got = {(r[0], r[1], r[2]) for r in new_performances
               if show_index.theatre_of(r[0]) == v and cf <= r[1] <= ct}
        if want != got:
            problems.append(f"{v}: written performances differ from its own programme inside {cf}..{ct} "
                            f"({len(got - want)} extra, {len(want - got)} missing)")
        why = implausible_drop(prev_stats.get(v), venue_report[v], min_rate=1, min_days=7)
        if why:
            problems.append(f"{v}: implausibly few performances from {res['source']} — {why}")
    if any(r[1] < floor or r[1] > end for r in new_performances):
        problems.append("a performance outside today..window end survived the merge")
    orphan_s = sorted({r[0] for r in new_performances} - set(show_index.shows))
    if orphan_s:
        problems.append(f"performances for unknown show ids: {', '.join(orphan_s[:5])}")
    stray = sorted({str(show_index.theatre_of(r[0])) for r in new_performances} - set(theatre_ids))
    if stray:
        problems.append(f"performances at theatres the app does not list: {', '.join(stray[:5])}")
    unmerged = sorted({r[0] for r in new_performances if show_index.canonical(r[0]) != r[0]})
    if unmerged:
        problems.append(f"performances still filed under a merged-away show: {', '.join(unmerged[:5])}")
    if any(not performance_row_ok(r, show_index.theatre_of(r[0])) for r in new_performances):
        problems.append("a performance row is not [show, date, HH:MM, hall, price]")
    print_official_table(venue_report)
    print_festival_table(fest_report)
    suspects = index.suspected_duplicates({r[0] for r in new_showtimes} | {m[0] for m in minted_log})
    show_suspects = show_index.suspected_duplicates({r[0] for r in new_performances}
                                                    | {m[0] for m in minted_show_log})
    held_all = (held_films + list(held_kept.values())
                + [x["held"] for x in fest_decisions if x.get("held")])
    identity_report = {"decisions": index.log, "minted": minted_log,
                       "held_ambiguous": held_all,
                       "merged_films": {m["drop"]: [m["into"], m["rule"], m["reason"]] for m in new_merges},
                       "suspected_duplicates": suspects,
                       "retired_films": {k: list(v) for k, v in retired_films.items()},
                       "theatre": {"decisions": show_index.log, "minted": minted_show_log,
                                   "suspected_duplicates": show_suspects,
                                   "merged": dict(show_index.merged),
                                   "retitled": {k: list(v) for k, v in retitled.items()},
                                   "minted_from_aggregator": {k: v for k, v in minted_from_agg.items() if v},
                                   "rehomed": [list(x) for x in rehomed],
                                   "confirmed_days": confirmed_days,
                                   "aggregator_dates_read": len(art_dates),
                                   "aggregator_other_venues": dict(art_other),
                                   "previous_rows_unknown_show": prev_unknown}}
    run_health(venue_report, [(c, "cinema") for c in cinema_ids] + [(t, "theatre") for t in theatre_ids],
               upcoming_counts(new_showtimes, new_performances, show_index.theatre_of, floor),
               upcoming_counts(old_showtimes, old_performances, show_index.theatre_of, floor),
               blocked, selfcheck, policy, agg, art_dates, problems,
               run_flags(secondary, th_official, venue_report) + festival_flags(fest_report)
               + ambiguous_flags(held_all, index))
    if problems:
        print("\nOFFICIAL-SOURCE SELF-CHECK FAILED — index.html left untouched:")
        for p_ in problems:
            print("  ✗", p_)
        CHANGES.write_text(json.dumps({"ran": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                       "aborted": problems, "official": venue_report,
                                       "festivals": fest_report, "prelim_rows": prelim_rows,
                                       "identity": identity_report, "network": session.summary()},
                                      ensure_ascii=False, indent=2), encoding="utf-8")
        return 3

    # Task 1c: LINKS prefers the programata film page when one was seen this run
    # (it has the richest synopsis/credits), else falls back to the venue page
    # already stored in links{} (setdefault above). This overwrites any venue page
    # that snuck in via the setdefault, making programata always win.
    for fid, purl in programata_links.items():
        links[fid] = purl

    # Task 1b: Ticket upgrade — for vlaikova and lumiere vlink pages, fetch the
    # page once and extract a film-specific ticket deep-link when present:
    #   vlaikova: an embed.urboapp.com link on the page
    #   lumiere:  an https://epaygo.bg/<digits> link on the page
    # Keep-previous: if the fetch fails or no deep-link is found, the page URL
    # already stored in vlinks is preserved.
    upgrade_venues = {"vlaikova", "lumiere"}
    upgraded = 0
    up_end = time.monotonic() + UPGRADE_SECONDS
    for (fid, vid), page_url in list(vlinks.items()):
        if vid not in upgrade_venues:
            continue
        from urllib.parse import urlparse as _up2
        lhost = _up2(page_url).netloc.removeprefix("www.")
        if any(_host(page_url) == h or _host(page_url).endswith("." + h) for h in OF.TICKET_HOSTS):
            continue  # a festival's ticket shop / film page: already the link to open
        # Only upgrade pages that are themselves on the allowlist (skip if we
        # already stored an embed.urboapp.com or epaygo.bg deep-link last run)
        if vid == "vlaikova" and "embed.urboapp.com" in lhost:
            continue  # already a deep-link ticket URL
        if vid == "lumiere" and "epaygo.bg" in lhost:
            continue  # already a deep-link ticket URL
        with session.deadline(max(0.0, up_end - time.monotonic())):
            soup = fetch(page_url, session)
        if soup is None:
            continue
        page_text = str(soup)
        if vid == "vlaikova":
            m = _URBO_RE.search(page_text)
            if m:
                vlinks[(fid, vid)] = m.group(0)
                upgraded += 1
        elif vid == "lumiere":
            m = _EPAYGO_RE.search(page_text)
            if m:
                vlinks[(fid, vid)] = m.group(0)
                upgraded += 1
    if upgraded:
        print(f"upgraded {upgraded} vlinks to deep-ticket URLs (urbo/epaygo)")

    def key(r): return (r[0], r[1], r[2])
    old_map = {key(r): r for r in old_showtimes}
    new_map = {key(r): r for r in new_showtimes}
    for k, r in new_map.items():
        if k not in old_map:
            diff.added.append({"type": "screening", "film": r[0], "venue": r[1], "date": r[2], "times": r[3]})
        elif sorted(old_map[k][3]) != sorted(r[3]):
            diff.changed.append({"type": "screening", "film": r[0], "venue": r[1], "date": r[2],
                                 "was": old_map[k][3], "now": r[3]})
    for k, r in old_map.items():
        if k not in new_map and r[1] in seen_venues:
            diff.removed.append({"type": "screening", "film": r[0], "venue": r[1],
                                 "date": r[2], "times": r[3], "reason": "cancelled or pulled"})

    def ckey(r):                          # a merged-away show's rows count under the record kept
        return (show_index.canonical(r[0]), r[1], r[2])
    old_pf = {ckey(r) for r in old_performances}
    new_pf = {key(r) for r in new_performances}
    for r in new_performances:
        if key(r) not in old_pf:
            diff.added.append({"type": "performance", "show": r[0], "date": r[1], "time": r[2]})
    for r in old_performances:
        # only a theatre whose programme was read this run can report a removal
        if (ckey(r) not in new_pf and r[1] >= floor
                and show_index.theatre_of(r[0]) in seen_theatres):
            diff.removed.append({"type": "performance", "show": r[0], "date": r[1],
                                 "time": r[2], "reason": "not on the theatre's own programme"})

    print("\n" + diff.summary())
    if diff.unreachable:
        print("unreachable, previous data kept:", ", ".join(diff.unreachable))
    if diff.stale:
        print("reachable but nothing parsed (markup drift?), previous data kept:",
              ", ".join(diff.stale))
    if diff.emptied:
        print("read, but listing no catalogued film — stale rows dropped:",
              ", ".join(diff.emptied))
    print_venue_table(venue_stats)
    session.print_report()

    report = {"ran": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "summary": diff.summary(), "added": diff.added, "removed": diff.removed,
              "changed": diff.changed, "unreachable": diff.unreachable,
              "stale": diff.stale, "emptied": diff.emptied, "venues": venue_stats,
              "official": venue_report, "prelim_from": prelim, "prelim_rows": prelim_rows,
              "festivals": fest_report, "identity": identity_report,
              "network": session.summary()}
    CHANGES.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.dry_run:
        print("dry run — index.html untouched")
        return 0

    # FESTROWS: the festival screenings at the box-office-only cinemas (Одеон, G8) and the
    # festival cinemas (BOOKING festival: Euro Cinema), each sold online by the festival.
    # Each upcoming one's sale state (sold out / not on sale yet / on sale: the festival's
    # own mark, else its epaygo page, else last run's, never guessed) and the epaygo page's
    # own place name. A screening epaygo places at another of those cinemas than the
    # festival's page said (CineLibri runs G8 and Euro Cinema at the same hour) moves
    # there, in SHOWTIMES too, before they are written (owner, 2026-10-29).
    fest_sale_v = fest_sale_venues(read_const_obj(src, "BOOKING"))
    festrows = box_office_festival_rows(fest_info, fest_screens, new_showtimes, fest_sale_v)
    sale_notes = []
    # each film's titles, to check that an epaygo page sells THAT film (two festival films at
    # one hour are told apart by their title, never by the slot; skeptic, 2026-10-29)
    film_titles = {}
    for fid_ in {r[0] for r in festrows} | {k_[0] for k_ in vlinks}:
        rec_ = index.films.get(fid_) or cinema_films.get(fid_) or {}
        film_titles[fid_] = sorted({x for x in (rec_.get("bg"), rec_.get("en"), rec_.get("originalTitle"))
                                    if isinstance(x, str) and x} | fest_titles.get(fid_, set()))
    ep_starts = {}
    with session.deadline(EPAYGO_SECONDS):
        festrows = festival_sale_states(festrows, fest_soldout, fest_info, read_festrows(src),
                                        today_iso, session.text, notes=sale_notes, titles=film_titles,
                                        seller=ep_starts)
    ep_moves = epaygo_relocations(festrows, fest_sale_v, own, notes=sale_notes)
    if ep_moves:
        festrows, new_showtimes, prelim_rows, prelim, ep_moved = apply_epaygo_relocations(
            ep_moves, festrows, new_showtimes, prelim_rows, prelim, set(FESTIVAL_VENUES), floor, own)
        fpage = {(s_[0], s_[2], s_[3]): s_[5] for s_ in fest_screens}
        for fid, _a, d, t_, b in ep_moved:
            pg = fpage.get((fid, d, t_))
            if (fid, b) not in vlinks and pg and allowed_festival_link(b, pg):
                vlinks[(fid, b)] = pg
        print(f"FESTROWS: {len(ep_moved)} screening(s) moved to the venue epaygo.bg names "
              f"({', '.join(f'{x[0]} {x[2]} {x[3]} {x[1]}->{x[4]}' for x in ep_moved[:3])})")
    # the seller's start time (owner, 2026-10-29): where the venue's programme and the ticket
    # seller disagree on a festival screening (Одеон 20:00, CineLibri and epaygo 20:30), the
    # row shows the seller's time instead (verified: its film, place, date, <= 90 min)
    festrows, new_showtimes, seller_fixed = festival_seller_times(
        festrows, new_showtimes, fest_info, ep_starts, notes=sale_notes)
    for fid, v, d, t_old, t_new, how in seller_fixed:
        for amap in (old_showattr.get(f"{fid}|{v}"), fresh_showattr.get((fid, v))):
            if amap and f"{d} {t_old}" in amap:
                amap.setdefault(f"{d} {t_new}", amap.pop(f"{d} {t_old}"))
        fest_ = next((r[4] for r in festrows if r[:4] == [fid, v, d, t_new]), None)
        if fest_ in fest_report:
            fest_report[fest_].setdefault("seller_time", []).append([fid, v, d, t_old, t_new, how])
    if seller_fixed:
        print(f"FESTROWS: {len(seller_fixed)} screening(s) at the seller's time, not the venue's ("
              + ", ".join(f"{x[0]} {x[1]} {x[2]} {x[3]}->{x[4]} ({x[5]})" for x in seller_fixed[:4]) + ")")
        report["festivals"] = fest_report
        CHANGES.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # a (film, venue) link to an epaygo.bg event that epaygo places at another venue (a
    # link kept from a run before the venue was told apart) never sells that venue's rows
    for k_, u_ in misplaced_vlinks(vlinks, festrows, film_titles):
        vlinks.pop(k_, None)
        sale_notes.append(f"VLINKS {k_[0]} {k_[1]}: {u_} is another venue's or film's screening, dropped")
    for n_ in sale_notes[:5]:
        print(f"  ! FESTROWS: {n_}")

    new_showtimes.sort(key=lambda r: (r[1], r[2], r[0]))
    new_performances.sort(key=lambda r: (r[1], r[2], r[0]))
    # each performance's own purchase page, where its theatre links one (PLINKS)
    old_plinks = [[show_index.canonical(e[0])] + e[1:] for e in read_plinks(src)]
    plinks = performance_links(new_performances, plink_own, plink_art, old_plinks, boxonly, plink_read,
                               no_carry={p[0] for p in new_performances if show_index.theatre_of(p[0]) == "opera"})

    out = src[:st_s] + emit_rows(new_showtimes) + src[st_e:]
    pf_s2, pf_e2, _ = extract_array(out, "PERFORMANCES")
    out = out[:pf_s2] + emit_rows(new_performances) + out[pf_e2:]
    # Records that no longer stand for anything leave the catalogue: minted films
    # superseded by an alias / catalogue film (no showtimes), and duplicate show
    # records merged into another (show_aliases.json "merge"; their performances
    # were moved above). Only minted films and merged-away shows — a hand-curated
    # catalogue record is never removed here.
    on_stage = {r[0] for r in new_performances}
    retired_shows = sorted(d for d, k in show_index.merged.items()
                           if d in show_index.shows and k in show_index.shows and d not in on_stage)
    for fid in retired_films:
        cinema_films.pop(fid, None)
        links.pop(fid, None)
    for sid in retired_shows:
        theatre_shows.pop(sid, None)
        links.pop(sid, None)
    for name, gone, retitle in (("FILMS", set(retired_films) | set(film_merges), {}),
                                ("SHOWS", set(retired_shows), retitled)):
        if not gone and not retitle:
            continue
        a_s, a_e, a_lit = extract_array(out, name)
        recs = json.loads(a_lit)
        kept = [r for r in recs if r.get("id") not in gone]
        for r in kept:
            if r.get("id") in retitle:
                r["title"] = retitle[r["id"]][1]
        out = out[:a_s] + json_for_script(kept) + out[a_e:]
        if gone:
            print(f"retired from {name}: {', '.join(sorted(gone & {r.get('id') for r in recs}))}")
        if retitle:
            print(f"{name}: {len(retitle)} minted title(s) now spelled as the theatre writes them")
    # per-title deep-links → LINKS=[[id,url],…]
    try:
        li_s, li_e, _ = extract_array(out, "LINKS")
        link_rows = sorted([k, v] for k, v in links.items())
        out = out[:li_s] + emit_rows(link_rows) + out[li_e:]
    except (KeyError, ValueError):
        pass
    # Programata links in VLINKS: allowed ONLY for (film, venue) pairs whose rows
    # are all preliminary (no confirmed row within the venue's official coverage).
    # A confirmed (film, venue) pair MUST never get a programata VLINKS entry.
    for fid, purl in programata_links.items():
        for vid in cinema_ids:
            pf = prelim.get(vid)
            if pf is None:
                continue  # no prelim_from means venue has no aggregator rows
            rows_for_pair = [r for r in new_showtimes if r[0] == fid and r[1] == vid]
            if not rows_for_pair:
                continue
            # "all preliminary" = every row's date is at or after the venue's prelim_from
            if all(r[2] >= pf for r in rows_for_pair):
                # Only add if allowed_vlink would pass for the venue (minus the programata block),
                # or if the venue has no allowlist entry but IS an aggregator-only venue.
                if (fid, vid) not in vlinks:
                    vlinks[(fid, vid)] = purl
    # per-(film, venue) ticket links → VLINKS=[[fid,venue,url],…]
    # Prune to only (film, venue) pairs that still have a showtime in new_showtimes,
    # and none for a venue whose BOOKING carries a dated `deep` page (Cinema City:
    # its film pages are chain-wide; the UI opens the cinema's page for the date).
    active_pairs = {(r[0], r[1]) for r in new_showtimes}
    # A programata link kept from an earlier run never serves a pair the venue's
    # own programme now lists (Cineland, aggregator-only until 2026-10-24): the
    # UI then opens the venue's BOOKING page instead.
    confirmed_pairs = {(r[0], r[1]) for r in new_showtimes
                       if prelim.get(r[1]) and r[2] < prelim[r[1]]}
    vlinks_pruned, deep_venues = drop_deep_vlinks(
        {k: venue_vlink(k[1], v) for k, v in vlinks.items() if k in active_pairs
         and not (k in confirmed_pairs and "programata.bg" in _host(v))},
        read_const_obj(src, "BOOKING"))
    if deep_venues:
        print(f"VLINKS: none for {', '.join(sorted(deep_venues))} (BOOKING.deep is the per-date page)")
    try:
        vl_s, vl_e, _ = extract_array(out, "VLINKS")
        vlink_rows = sorted([fid, vid, url] for (fid, vid), url in vlinks_pruned.items())
        out = out[:vl_s] + emit_rows(vlink_rows) + out[vl_e:]
        print(f"wrote VLINKS: {len(vlink_rows)} entries ({len(vlinks_pruned)} unique film+venue pairs)")
        # Report per-venue counts
        from collections import Counter as _Ctr
        venue_counts = _Ctr(vid for _, vid, _ in vlink_rows)
        for vid, cnt in sorted(venue_counts.items()):
            print(f"  {vid}: {cnt} vlink(s)")
    except (KeyError, ValueError):
        print("VLINKS constant not found in index.html — skipping VLINKS update "
              "(add 'const VLINKS=[];' to src/data.html between the SOFIA-DATA markers)")
    # which listings are preliminary: per venue, every date on/after PRELIM_FROM
    out = write_prelim_from(out, prelim)
    # festival screenings a venue's covered programme does not list: per row
    out = write_prelim_rows(out, prelim_rows)
    # performances a theatre sells only at its box office (no "Купи билет" for them)
    try:
        out = write_boxonly(out, boxonly)
        print(f"wrote BOXONLY: {len(boxonly)} box-office-only performance(s)")
    except KeyError:
        print("BOXONLY/PRELIM_ROWS constant not found — skipping BOXONLY update")
    try:
        out = write_plinks(out, plinks)
        from collections import Counter as _PC
        _pc = _PC(show_index.theatre_of(e[0]) for e in plinks)
        print(f"wrote PLINKS: {len(plinks)} performance(s) open their own purchase page ("
              + ", ".join(f"{k}: {n}" for k, n in sorted(_pc.items(), key=lambda x: str(x[0]))) + ")")
    except KeyError:
        print("PLINKS/PRELIM_ROWS constant not found: skipping PLINKS update")
    # festival screenings at the box-office-only cinemas (Одеон, G8) and the festival
    # cinemas (Euro Cinema): sold online (FESTROWS, computed before SHOWTIMES were written)
    try:
        out = write_festrows(out, festrows)
        print(f"wrote FESTROWS: {len(festrows)} festival screening(s) at box-office-only / festival cinemas "
              f"({sum(1 for r in festrows if r[6] == 'soldout')} sold out, "
              f"{sum(1 for r in festrows if r[6] == 'notyet')} not on sale yet)")
    except KeyError:
        print("FESTROWS/PRELIM_ROWS constant not found — skipping FESTROWS update")
    # aggregator-sourced links: theatre.art.bg show pages and programata.bg cinema pages
    # (only those that ended up in the published LINKS / VLINKS).
    def _agg_domain_of(url):
        try:
            from urllib.parse import urlparse as _up
            h = _up(url).netloc.lower()
            if h.startswith("www."):
                h = h[4:]
            if h == "theatre.art.bg" or h.endswith(".theatre.art.bg"):
                return "theatre.art.bg"
            if h == "programata.bg" or h.endswith(".programata.bg"):
                return "programata.bg"
        except Exception:
            pass
        return None
    agglinks = {}
    # Theatre shows: only those whose link was SOURCED from the aggregator
    # (status=="none" or past official coverage), not official shows whose URL
    # happens to be on theatre.art.bg (e.g. Sfumato's own box office).
    for sid in _agg_sourced_sids:
        if sid in links:
            agglinks[sid] = "theatre.art.bg"
    # Cinema films: every programata.bg VLINKS entry is aggregator-sourced.
    for (fid, vid), url in vlinks_pruned.items():
        d = _agg_domain_of(url)
        if d:
            agglinks[f"{fid}|{vid}"] = d
    try:
        out = write_agglinks(out, agglinks)
    except (KeyError, ValueError):
        pass   # AGGLINKS not in this build yet — harmless
    # PREMIERES: write collected premiere dates.
    # show: keys — theatre shows where m.get("premiere") is True in official rows.
    # film: keys — Cinema City films where releaseDate is within the window; Кино
    # Арена and Cine Grand do not expose an equivalent field.
    premieres_out = {k: sorted(v) for k, v in sorted(premiere_dates.items())}
    try:
        out = write_premieres(out, premieres_out)
        print(f"wrote PREMIERES: {len(premieres_out)} shows with premiere dates")
    except (KeyError, ValueError):
        pass   # PREMIERES not in this build yet — harmless
    # FESTMARK: the films each festival's own programme lists among the rows shown
    festmark = festival_marks(fest_info, new_showtimes, OF.NAMES)
    try:
        out = write_festmark(out, festmark)
        print("wrote FESTMARK: " + (", ".join(f"{f} {len(v['films'])} film(s)"
                                             for f, v in festmark.items()) or "no festival rows shown"))
    except (KeyError, ValueError):
        pass   # no VLINKS line to anchor it — harmless, the app marks nothing
    # per-screening language-version and format labels (CODE-09)
    # Build showattr: start from old (keep-previous), overlay with this run's fresh data,
    # then prune to only (film, venue) pairs still in new_showtimes.
    active_st_pairs = {(r[0], r[1]) for r in new_showtimes}
    showattr_merged = {}
    for key_str, times_map in old_showattr.items():
        parts = key_str.split("|", 1)
        if len(parts) == 2:
            pair = (parts[0], parts[1])
            if pair in active_st_pairs:
                showattr_merged[pair] = dict(times_map)
    for (fid, vid), times_map in fresh_showattr.items():
        if (fid, vid) in active_st_pairs:
            showattr_merged[(fid, vid)] = times_map
    # ...and, within a pair, to the screenings still listed: a refresh during the day finds
    # the venue's earlier screenings gone, so last run's labels for them must go too (the
    # gate fails on a SHOWATTR time with no SHOWTIMES row, as on 2026-11-04 at 15:50).
    st_slots = {}
    for r in new_showtimes:
        st_slots.setdefault((r[0], r[1]), set()).update(f"{r[2]} {t}" for t in (r[3] or []))
    for pair in list(showattr_merged):
        kept = {k: v for k, v in showattr_merged[pair].items() if k in st_slots.get(pair, ())}
        if kept:
            showattr_merged[pair] = kept
        else:
            del showattr_merged[pair]
    showattr_out = {f"{fid}|{vid}": v for (fid, vid), v in sorted(showattr_merged.items())}
    try:
        out = write_showattr(out, showattr_out)
        total_attr = sum(len(v) for v in showattr_out.values())
        print(f"wrote SHOWATTR: {len(showattr_out)} film+venue keys, {total_attr} timed entries")
    except KeyError as _e:
        print("SHOWATTR/PRELIM_ROWS constant not found — skipping SHOWATTR update "
              "(add 'const SHOWATTR={};' to src/data.html between the SOFIA-DATA markers)")
    stamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    out = re.sub(r'"?lastValidated"?\s*:\s*"[^"]*"', f'"lastValidated":"{stamp}"', out)
    # The rolling window (CODE-01): the stored window is this run's, today ..
    # today + the horizon, and SNAPSHOT.generated says when (Europe/Sofia).
    generated = LW.generated_stamp()
    out = write_snapshot(out, floor, end, generated)
    cl = find_prop_array(out, "changelog")
    if cl:
        changelog = diff.added[:40] + diff.removed[:40] + diff.changed[:40]
        out = out[:cl[0]] + json_for_script(changelog) + out[cl[1]:]

    html_path.write_text(out, encoding="utf-8")
    # Hall carry-over: for every theatre whose programme was read this run (and gave
    # halls), store the halls in official_state.json so future ticket-list-only runs
    # can fill in the hall field. A ticket-list read never calls write_halls.
    for v, res in th_official.items():
        if (venue_report.get(v) or {}).get("status") == "official":
            rr_v = th_resolved.get(v, {})
            hall_rows = [(sid, d, t, m.get("hall"))
                         for sid, d, t, m, _title in rr_v.get("rows", []) + rr_v.get("extra_rows", [])
                         if m.get("hall")]
            if hall_rows:
                VS.write_halls(state, v, hall_rows, today_iso)
    save_run_state(state, venue_report, agg, art_dates, today_iso, generated, th_official)
    # Persist the arthouse-film catalogue (keep-previous union of old + newly minted);
    # inject_films.py merges it into FILMS before the build gate.
    CINEMA_FILMS.write_text(json.dumps(cinema_films, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    # Merged-away film records and where they went (FILM_REDIRECT, share pages).
    if film_merges or FI.MERGES_PATH.exists():
        FI.save_merges(film_merges)
    # Same for synthesised theatre shows; inject_shows.py merges into SHOWS.
    THEATRE_SHOWS.write_text(json.dumps(theatre_shows, ensure_ascii=False, indent=1),
                             encoding="utf-8")
    print(f"wrote {html_path.name}, {CHANGES.name}, {CINEMA_FILMS.name} "
          f"({len(cinema_films)} arthouse films) and {THEATRE_SHOWS.name} "
          f"({len(theatre_shows)} theatre shows)")
    # Festival film pages: details and posters into film_info.json, only where the
    # app has nothing better (festival_details); fetch_film_info.py runs next and
    # inject_data.py applies the poster policy to every image.
    if fest_films_used:
        def _load(path):
            try:
                v = json.loads(path.read_text(encoding="utf-8"))
                return v if isinstance(v, dict) else {}
            except (OSError, ValueError):
                return {}
        film_info, tmdb, flp = _load(FILM_INFO), _load(TMDB_FILMS), _load(FILM_LINK_POSTERS)
        gains = defaultdict(int)
        for fid, (film, fest) in sorted(fest_films_used.items()):
            entry, gained = festival_details(film, index.films.get(fid) or cinema_films.get(fid),
                                             film_info.get(fid), tmdb.get(fid), bool(flp.get(fid)))
            if gained:
                film_info[fid] = entry
                for g in gained:
                    gains[g] += 1
                    fest_report[fest].setdefault("gained", {}).setdefault(g, 0)
                    fest_report[fest]["gained"][g] += 1
        if gains:
            FILM_INFO.write_text(json.dumps(film_info, ensure_ascii=False, indent=1), encoding="utf-8")
            report["festivals"] = fest_report
            CHANGES.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"festival details -> {FILM_INFO.name}: "
              + (", ".join(f"{k} {v}" for k, v in sorted(gains.items())) or "nothing new"))
    # The last lines are what refresh_all.py keeps as this step's tail.
    for kind, label in (("cinema", "cinema"), ("theatre", "theatre")):
        by = defaultdict(list)
        for vid, r in venue_report.items():
            if r.get("kind", "cinema") == kind:
                by[r["status"]].append(vid)
        print(f"{label} programmes: {len(by['official'])} official, {len(by['unreachable'])} kept-previous"
              + (f" ({', '.join(by['unreachable'])})" if by["unreachable"] else "")
              + f", {len(by['none'])} aggregator-only ({', '.join(by['none']) or '—'})")
    print(f"{len(minted_log)} film(s) and {len(minted_show_log)} show(s) minted "
          f"({sum(len(x) for x in minted_from_agg.values())} show(s) from theatre.art.bg preliminary rows), "
          f"{len(retitled)} minted show title(s) respelled; "
          f"{len(retired_films)} film(s) and {len(retired_shows)} show(s) retired; "
          f"{len(suspects)} + {len(show_suspects)} suspected duplicate(s); "
          f"{len(ambiguous_flags(held_all))} film title(s) held back as ambiguous")
    print("festivals: " + "; ".join(
        f"{f} {r['status']} ({r.get('confirmed', 0)} confirmed, {r.get('prelim_row', 0)} preliminary "
        f"per row, {r.get('prelim_date', 0)} by date, {len(r.get('contradicted') or [])} contradicted)"
        for f, r in fest_report.items()) + f"; PRELIM_ROWS {len(prelim_rows)}")
    print("PRELIM_FROM " + json.dumps(prelim, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
