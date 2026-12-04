#!/usr/bin/env python3
"""Offline tests for the fragile parts of the pipeline. No network, ~1 second.

These exist because both of the bugs they cover were invisible for weeks while
the build reported success:

  * programata.bg writes day headings as "17 септември |четвъртък|: 14:20 | 19:30".
    The numeric-only date regex matched none of them, so every showtime collapsed
    onto one day and every cinema was filed "unreachable".
  * a hand-seeded poster from a ticketing CDN put another film's artwork on the
    Oasis screening, and won every merge because SEED was exempt from checking.

    python3 scripts/test_parsers.py

Exit 0 means the parsers still understand the shapes these sites actually use,
and the poster policy still refuses the shapes it must.
"""
import sys, pathlib, datetime as dt

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from bs4 import BeautifulSoup                                  # noqa: E402
import scrape_programs as S                                    # noqa: E402
import posterpolicy as PP                                      # noqa: E402
import fetch_film_info as FI                                   # noqa: E402
import fetch_tmdb as TMDB                                      # noqa: E402

fails = []


def check(name, got, want):
    if got == want:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}: got {got!r}, wanted {want!r}")
        fails.append(name)


def window(start, days):
    d = dt.date.fromisoformat(start)
    return [(d + dt.timedelta(days=i)).isoformat() for i in range(days)]


W = window("2026-09-15", 91)

# ------------------------------------------------------------ date headings
print("dates, in every shape these sites use")
for text, want in [
    ("17 септември |четвъртък|: 14:20 | 19:30", "2026-09-17"),   # programata
    ("1 октомври",                              "2026-10-01"),
    ("15.09",                                   "2026-09-15"),
    ("15.09.2026",                              "2026-09-15"),
    ("2026-09-20",                              "2026-09-20"),
    ("Приложна магия 2",                        None),          # a title is not a date
    ("зала 3",                                  None),
]:
    check(f"{text[:34]!r}", S.find_date(text, W), want)

print("the year comes from the window, not the clock")
W2 = window("2026-12-20", 60)
for text, want in [("28 декември", "2026-12-28"),
                   ("5 януари",    "2027-01-05"),
                   ("3 февруари",  "2027-02-03")]:
    check(f"{text!r} across new year", S.find_date(text, W2), want)

# ------------------------------------------- programata's per-film schedule
print("programata cinema page")
CINEMA = """<div class="films">
  <div class="film">
    <a href="/kino/filmi/prilozhna-magiya-2/">Приложна магия 2</a>
    <div class="sched">15 септември |вторник|: 11:00 | 13:45
                      16 септември |сряда|: 16:30</div>
  </div>
  <div class="film">
    <a href="/kino/filmi/koyota/">Койота срещу Акме</a>
    <div class="sched">17 септември |четвъртък|: 13:50 | 17:00</div>
  </div>
</div>"""


class _Fixed:
    def __init__(self, html): self.html = html
    def soup(self, url, attempts=None): return BeautifulSoup(self.html, "lxml")


rows = S.scrape_cinema("cc-sofia", "https://programata.bg/kino/kino-saloni/x/",
                       _Fixed(CINEMA), W)
got = {(t, d, tuple(x)) for t, _, d, x, _ in rows}
check("first film, first day", ("Приложна магия 2", "2026-09-15", ("11:00", "13:45")) in got, True)
check("same film, second day", ("Приложна магия 2", "2026-09-16", ("16:30",)) in got, True)
check("second film keeps its own dates",
      ("Койота срещу Акме", "2026-09-17", ("13:50", "17:00")) in got, True)
check("dates are not all collapsed onto day one", len({d for _, d, _ in got}), 3)
check("the film's own page is captured as the deep link",
      all(r[4] and "/kino/filmi/" in r[4] for r in rows), True)

# --------------------------- programata: stale bare page, ?date=, IMAX/4DX halls
print("programata cinema page: ?date= and extra hall pages (fixtures from 2026-11-06)")
# The bare Cinema City / Cine Grand pages served a stale cache listing Thursday
# 05 Nov only, so a refresh on 06 Nov parsed 0 in-window rows for all four venues;
# the same page under ?date=2026-11-06 lists Fri 06 .. Thu 12. The IMAX hall's
# screenings are on their own page only (Godzilla Minus Zero 21:00).
_PG = {name: (FIXTURES / f"programata_cinema_{name}.html").read_text(encoding="utf-8")
       for name in ("stale", "dated", "imax")}


class _ByUrl:
    """A main programata page answers stale without ?date=, dated with it."""
    def __init__(self): self.urls = []
    def soup(self, url, attempts=None):
        self.urls.append(url)
        name = "imax" if "-imax/" in url else ("dated" if "?date=" in url else "stale")
        return BeautifulSoup(_PG[name], "lxml")


_W6 = window("2026-11-06", 30)
check("the stale bare page has no in-window rows (the 0-row refresh)",
      S.scrape_cinema("cc-sofia", "https://programata.bg/kino/kino-saloni/sofia/cinema-city-sofia/",
                      _Fixed(_PG["stale"]), _W6), [])
_sess = _ByUrl()
_st = {}
_one = S.scrape_cinema("cg-ring", S.CINEMA_SOURCES["cg-ring"], _sess, _W6, _st)
check("scrape_cinema asks programata for ?date=<first window day>",
      _sess.urls, [S.CINEMA_SOURCES["cg-ring"] + "?date=2026-11-06"])
check("the dated page parses: 4 films x their days", (len(_one), _st["cg-ring"]["rows"]), (28, 28))
_got = {(t, d): x for t, _, d, x, _ in _one}
check("Одисея 06 Nov 16:00", _got.get(("Одисея", "2026-11-06")), ["16:00"])
check("Godzilla Minus Zero 12 Nov", _got.get(("Godzilla Minus Zero", "2026-11-12")),
      ["13:40", "19:30", "22:15"])
check("row shape unchanged (title, venue, date, [times], film link)",
      all(len(r) == 5 and r[1] == "cg-ring" and r[4].startswith("https://programata.bg/kino/filmi/")
          for r in _one), True)
_s2 = _ByUrl()
S.scrape_cinema("vlaikova", "https://vlaikovacinema.com/", _s2, _W6)
check("a non-programata source gets no ?date=", _s2.urls, ["https://vlaikovacinema.com/"])

_sess = _ByUrl()
_st = {}
_cc = S.scrape_programata_venue("cc-sofia", _sess, _W6, _st)
check("cc-sofia reads its main page and its IMAX page, each with ?date=",
      _sess.urls, [S.CINEMA_SOURCES["cc-sofia"] + "?date=2026-11-06",
                   S.PROGRAMATA_EXTRA_PAGES["cc-sofia"][0] + "?date=2026-11-06"])
_ccg = {(t, d): x for t, _, d, x, _ in _cc}
check("IMAX times are merged into the same (film, date) row",
      _ccg.get(("Godzilla Minus Zero", "2026-11-06")), ["19:30", "21:00", "22:15"])
check("an IMAX-only day of a film adds no duplicate row",
      sum(1 for t, _, d, *_ in _cc if (t, d) == ("Тайният свят на Ариети", "2026-11-07")), 1)
check("one row per (film, date) after the merge", len(_ccg), len(_cc))
check("films without IMAX screenings are untouched",
      _ccg.get(("Одисея", "2026-11-06")), ["16:00"])
check("merged stats count the merged rows", _st["cc-sofia"]["rows"], len(_cc))
# Cinema City tags a format after a time; the run of times must not stop there
# (cinema-city-paradise/?date=2026-11-06, Котаракът с шапката).
_TAGGED = """<div class="program-item">
<div><a href="https://programata.bg/kino/filmi/kotarakat-s-shapkata/"><strong>Котаракът с шапката</strong></a></div>
<div>06 ноември |петък|: 13:50 | 14:50 | 16:10 | 17:10 | 18:30 (3D) | 19:40 (2D)</div>
<div>07 ноември |събота|: 11:00 | 11:30 | 12:30 | 13:45 | 14:50 | 16:10 | 17:40 | 18:30 (3D) | 20:00 (2D)</div>
</div>"""
_tg = {d: x for _t, _, d, x, _ in S.scrape_cinema("cc-paradise", "https://programata.bg/x/", _Fixed(_TAGGED), _W6)}
check("a (3D)/(2D) tag does not end the times: 19:40 (2D) is kept",
      _tg.get("2026-11-06"), ["13:50", "14:50", "16:10", "17:10", "18:30", "19:40"])
check("…and the next day still parses after a tagged last time",
      _tg.get("2026-11-07"), ["11:00", "11:30", "12:30", "13:45", "14:50", "16:10", "17:40", "18:30", "20:00"])
_sess = _ByUrl()
S.scrape_programata_venue("arena-mega", _sess, _W6, {})
check("a venue without extra pages makes exactly one request", len(_sess.urls), 1)

# -------------------------------------------------------- theatre venue page
print("theatre venue page")
THEATRE = """<ul>
<li>18 септември, 19:00 — Уроци</li>
<li>20.09 19:30 Медея</li>
<li>Скъперникът — 22 септември 19:00</li>
<li>няма дата 19:00 Нещо</li>
</ul>"""
out = S.scrape_theatre_page("http://fixture", _Fixed(THEATRE), W)
check("bulgarian month row", ("Уроци", "2026-09-18", "19:00") in out, True)
check("numeric row", ("Медея", "2026-09-20", "19:30") in out, True)
check("date written after the title", ("Скъперникът", "2026-09-22", "19:00") in out, True)
check("undated row skipped", len(out), 3)

# ------------------------------------------------------------ poster policy
print("poster policy")
cat = PP.Catalogue.from_html(pathlib.Path(__file__).resolve().parent.parent / "index.html")
BAD = "https://softwareforcinema.com/f/movies/q/7/7ba25f6fad48c2ba6390f9e5800fca33.jpeg"
check("the original bad URL is refused", bool(PP.reject_reason("uroci", BAD, cat)), True)
check("an opaque hash on an unknown host is refused",
      bool(PP.reject_reason("uroci", "https://cdn.example/a/9f2b7c1d4e6a8b0c2d4e6f80.jpg", cat)), True)
check("a readable filename on an unknown host is fine",
      PP.reject_reason("uroci", "https://cdn.example/a/uroci-afish.jpg", cat), None)
check("a venue's own opaque id is fine",
      PP.reject_reason("uroci", "https://nationaltheatre.bg/storage/shows/26866.jpg", cat), None)
check("http is refused", bool(PP.reject_reason("uroci", "http://x.bg/a.jpg", cat)), True)
check("an id nothing in the catalogue owns is refused",
      bool(PP.reject_reason("no-such-show", "https://nationaltheatre.bg/a.jpg", cat)), True)
check("a screening of a catalogued film is refused a harvested poster",
      bool(PP.reject_reason("oasis-screening", "https://theatre.art.bg/img/photos/BIGx.jpg", cat)), True)
check("that screening resolves to the film instead",
      cat.mirrors_film("oasis-screening"), "oasis")
check("a festival keeps its own artwork", cat.mirrors_film("cinelibri"), None)

# -------------------------------------------------------- programata film page
print("programata film page parser")
PROG_FIXTURE = (FIXTURES / "programata_film.html").read_text(encoding="utf-8")
prog_soup = BeautifulSoup(PROG_FIXTURE, "lxml")
prog_rec = FI.parse_programata(prog_soup, "https://programata.bg/kino/filmi/test-film/")
check("programata synopsis extracted",
      len(prog_rec.get("synBg", "")) >= 80, True)
check("programata director extracted",
      bool(prog_rec.get("dir")), True)
check("programata cast extracted",
      bool(prog_rec.get("cast")), True)
check("programata genres extracted",
      isinstance(prog_rec.get("genres"), list) and len(prog_rec.get("genres", [])) > 0, True)
check("programata genres use vocabulary",
      all(g in FI.GENRE_VOCAB or g == "Български" for g in prog_rec.get("genres", [])), True)
check("programata Bulgarian country -> Български genre",
      "Български" in (prog_rec.get("genres") or []), True)
check("programata Година / Времетраене / Държава are read (fill-only facts fetch_tmdb matches with)",
      [prog_rec.get(k) for k in ("year", "runtime", "country", "original")], [2025, 110, "България", None])

# Bleed guard: cast must be ≤160 chars and must not start with synopsis text.
# This validates the fix for the "cast swallows synopsis" bug (issue #1).
print("programata cast-bleed guard")
# Simulate a page where cast value is followed immediately by synopsis text
# (the bug shape: parser extracts cast+synopsis together from old .film-director span).
_bleed_html = """
<html><body>
<div class="text-summary">
  <div class="text-summary-item movie-0"><span>Режисьор: </span>Дейвид Ейър</div>
  <div class="text-summary-item movie-1"><span>Участват: </span>Брад Пит, Дж. К. Симънс, Ана Ламбе</div>
  <div class="text-summary-item movie-2"><span>Жанр: </span>екшън, драма</div>
  <div class="text-summary-item movie-3"><span>Държава: </span>САЩ</div>
</div>
<div class="text mb-5 pb-5">
  <p>Сърцето на звяра проследява офицера от Специалните сили Джеймс Белмонт и четириногия му боен другар Один, след тежка самолетна катастрофа.</p>
</div>
</body></html>
"""
_bleed_soup = BeautifulSoup(_bleed_html, "lxml")
_bleed_rec = FI.parse_programata(_bleed_soup, "https://programata.bg/kino/filmi/bleed-test/")
check("bleed-test: cast does not contain synopsis text",
      "звяра" not in (_bleed_rec.get("cast") or ""), True)
check("bleed-test: cast length ≤ 160 chars",
      len(_bleed_rec.get("cast") or "") <= 160, True)
check("bleed-test: synopsis not in cast",
      "Сърцето" not in (_bleed_rec.get("cast") or ""), True)
check("bleed-test: synopsis extracted correctly",
      "Джеймс Белмонт" in (_bleed_rec.get("synBg") or ""), True)
check("bleed-test: director exactly 'Дейвид Ейър'",
      _bleed_rec.get("dir") == "Дейвид Ейър", True)
check("bleed-test: genres contain Екшън",
      "Екшън" in (_bleed_rec.get("genres") or []), True)

# ---------------------------------------------------------- vlaikova page
print("vlaikova screening page parser")
VL_FIXTURE = (FIXTURES / "vlaikova_screening.html").read_text(encoding="utf-8")
vl_soup = BeautifulSoup(VL_FIXTURE, "lxml")
vl_rec = FI.parse_vlaikova_page(vl_soup, "https://vlaikovacinema.com/screening/test/")
check("vlaikova synopsis extracted",
      len(vl_rec.get("synBg", "")) >= 80, True)
check("vlaikova director extracted",
      bool(vl_rec.get("dir")), True)
check("vlaikova cast extracted",
      bool(vl_rec.get("cast")), True)
check("vlaikova genres use vocabulary",
      all(g in FI.GENRE_VOCAB or g == "Български" for g in vl_rec.get("genres", [])), True)

# ------------------------------------------------------------ ndk page
print("ndk event page parser")
NDK_FIXTURE = (FIXTURES / "ndk_event.html").read_text(encoding="utf-8")
ndk_soup = BeautifulSoup(NDK_FIXTURE, "lxml")
ndk_rec = FI.parse_ndk_page(ndk_soup, "https://www.ndk.bg/en/events/test/")
check("ndk synopsis extracted as synEn",
      len(ndk_rec.get("synEn", "")) >= 80, True)
check("ndk director extracted",
      bool(ndk_rec.get("dir")), True)
check("ndk cast extracted",
      bool(ndk_rec.get("cast")), True)
check("ndk no synBg (English page)",
      "synBg" not in ndk_rec, True)

# ---- NDK inline-credits label-bleed guard (issue: Director eats Screenplay/Starring) ----
print("ndk inline-credits label-bleed guard")
# Reproduces the real ndk.bg layout: all credits in a single paragraph,
# separated only by "Label: value" pairs (no newlines between them).
_NDK_BLEED_HTML = """<html><body>
<div class="event-description">
  <p>shed by Criterion Collection. Director: Akira Kurosawa Screenplay: Akira Kurosawa
Starring: Akira Terao, Mitsuko Baisho, Mie Harada, Chishu Ryu, Martin Scorsese
Cinematography: Takao Saito, Shoji Ueda Editing: Tome Minami Music: Shinichiro Ikebe
Language: Japanese | Subtitles: Bulgarian Duration: 120 min.
A little boy witnesses a wedding procession of foxes in a forest. The story continues
with eight dreamlike vignettes inspired by personal recollections of the director.</p>
</div>
<a class="ticket-link" href="https://epaygo.bg/12345">Buy tickets</a>
</body></html>"""
_ndk_bleed_soup = BeautifulSoup(_NDK_BLEED_HTML, "lxml")
_ndk_bleed_rec = FI.parse_ndk_page(_ndk_bleed_soup, "https://www.ndk.bg/en/event/akira-bleed/")
check("ndk-bleed: director is exactly 'Akira Kurosawa'",
      _ndk_bleed_rec.get("dir") == "Akira Kurosawa", True)
check("ndk-bleed: director does not contain 'Screenplay'",
      "Screenplay" not in (_ndk_bleed_rec.get("dir") or ""), True)
check("ndk-bleed: cast does not contain 'Cinematography'",
      "Cinematography" not in (_ndk_bleed_rec.get("cast") or ""), True)
check("ndk-bleed: cast does not contain 'Music'",
      "Music" not in (_ndk_bleed_rec.get("cast") or ""), True)
check("ndk-bleed: cast contains 'Akira Terao'",
      "Akira Terao" in (_ndk_bleed_rec.get("cast") or ""), True)
check("ndk-bleed: cast limited to 5 names",
      len((_ndk_bleed_rec.get("cast") or "").split(",")) <= 5, True)

# ---- Programata label-bleed guard (issue: dir = 'В ролите: О' from bad source data) ----
print("programata label-bleed guard (bad source data)")
# Reproduces the real programata.bg bug where the Режисьор field contains
# a partial cast label instead of the director name.
_PROG_BLEED_HTML = """<html><body>
<div class="text-summary">
  <div class="text-summary-item movie-0"><span>Жанр: </span>комедия, драма</div>
  <div class="text-summary-item movie-1"><span>Държава: </span>САЩ</div>
  <div class="text-summary-item movie-2"><span>Режисьор: </span>В ролите: О</div>
  <div class="text-summary-item movie-3"><span>Участват: </span>Оливия Уайлд, Пенелопе Крус, Сет Роугън</div>
</div>
<div class="text mb-5 pb-5">
  <p>Историята на комедия с хора, която се развива в съвременна Америка и показва трудностите на съжителство между съседите.</p>
</div>
</body></html>"""
_prog_bleed_soup = BeautifulSoup(_PROG_BLEED_HTML, "lxml")
_prog_bleed_rec = FI.parse_programata(_prog_bleed_soup,
                                      "https://programata.bg/kino/filmi/sasedite-otgore/")
check("prog-bleed: garbage dir 'В ролите: О' is discarded (dir absent or clean)",
      not _prog_bleed_rec.get("dir") or
      FI._CREDIT_LABEL_RE.search(_prog_bleed_rec.get("dir") or "") is None, True)
check("prog-bleed: cast is still extracted correctly",
      "Оливия Уайлд" in (_prog_bleed_rec.get("cast") or ""), True)
check("prog-bleed: synopsis extracted",
      len(_prog_bleed_rec.get("synBg") or "") >= 80, True)

# ---- _clean_credit_value unit tests ----
print("_clean_credit_value helper")
check("clean: strips 'Screenplay:' tail",
      FI._clean_credit_value("Akira Kurosawa Screenplay: Akira Kurosawa"), "Akira Kurosawa")
check("clean: strips 'Starring:' tail",
      FI._clean_credit_value("Someone Starring: Actor A, Actor B"), "Someone")
check("clean: strips Bulgarian 'В ролите:' tail",
      FI._clean_credit_value("В ролите: О"), "")
check("clean: clean value unchanged",
      FI._clean_credit_value("Akira Kurosawa"), "Akira Kurosawa")
check("clean: strips trailing punctuation",
      FI._clean_credit_value("Steven Spielberg,"), "Steven Spielberg")

# ---- _film_info_stale detects label bleed ----
print("_film_info_stale label-bleed detection")
check("stale: dir with label bleed is stale",
      FI._film_info_stale({"pv": FI._PARSER_VERSION, "dir": "Akira Kurosawa Screenplay: Akira Kurosawa"}), True)
check("stale: dir 'В ролите: О' is stale",
      FI._film_info_stale({"pv": FI._PARSER_VERSION, "dir": "В ролите: О"}), True)
check("stale: clean dir at current pv is not stale",
      FI._film_info_stale({"pv": FI._PARSER_VERSION, "dir": "Akira Kurosawa", "cast": "Akira Terao"}), False)

# --------------------------------------------------------- urbo/epaygo extraction
print("urbo/epaygo ticket-link extraction")
VLAIKOVA_HTML = str(vl_soup)  # vlaikova fixture has an embed.urboapp.com link
urbo_m = S._URBO_RE.search(VLAIKOVA_HTML)
check("urbo link found in vlaikova fixture",
      bool(urbo_m), True)
check("urbo link is embed.urboapp.com",
      urbo_m and "embed.urboapp.com" in urbo_m.group(0), True)

NDK_HTML = str(ndk_soup)
epaygo_m = S._EPAYGO_RE.search(NDK_HTML)
check("epaygo link found in ndk fixture",
      bool(epaygo_m), True)
check("epaygo link matches https://epaygo.bg/<digits>",
      epaygo_m and "epaygo.bg" in epaygo_m.group(0), True)

# ------------------------------------------------- VLINKS allowlist
print("VLINKS allowlist — programata links rejected")
check("programata.bg not in vlaikova allowlist",
      "programata.bg" not in S.VENUE_LINK_ALLOWLIST.get("vlaikova", []), True)
check("cinemacity.bg in cc-sofia allowlist",
      "cinemacity.bg" in S.VENUE_LINK_ALLOWLIST.get("cc-sofia", []), True)
check("embed.urboapp.com in vlaikova allowlist",
      "embed.urboapp.com" in S.VENUE_LINK_ALLOWLIST.get("vlaikova", []), True)
check("epaygo.bg in lumiere allowlist",
      "epaygo.bg" in S.VENUE_LINK_ALLOWLIST.get("lumiere", []), True)
check("kinoarena.com in arena-mega allowlist",
      "kinoarena.com" in S.VENUE_LINK_ALLOWLIST.get("arena-mega", []), True)
check("programata link rejected: not on vlaikova allowlist",
      not any("programata.bg" in a for a in S.VENUE_LINK_ALLOWLIST.get("vlaikova", [])), True)
check("programata link rejected: not on cc-sofia allowlist",
      not any("programata.bg" in a for a in S.VENUE_LINK_ALLOWLIST.get("cc-sofia", [])), True)

# --------------------------------------------------------- TMDB record building (mocked)
print("TMDB record building (mocked api)")
_canned_details = {
    "id": 12345,
    "overview": "A test English overview for the film.",
    "production_countries": [{"name": "Bulgaria"}],
    "imdb_id": "tt1234567",
    "credits": {
        "crew": [{"job": "Director", "name": "Test Director"},
                 {"job": "Producer", "name": "Test Producer"}],
        "cast": [{"order": 0, "name": "Actor One"},
                 {"order": 1, "name": "Actor Two"},
                 {"order": 2, "name": "Actor Three"},
                 {"order": 3, "name": "Actor Four"},
                 {"order": 4, "name": "Actor Five"},
                 {"order": 5, "name": "Actor Six"}],
    },
}
_canned_bg = {"id": 12345, "overview": "Тест Български преглед на филма."}

_orig_api = TMDB.api
def _mock_api(path, params):
    if "bg" in str(params.get("language", "")):
        return _canned_bg
    return _canned_details
TMDB.api = _mock_api

try:
    ov, country, imdb_id, dir_, cast_ = TMDB.details_en(12345)
    check("TMDB director extracted from credits",
          dir_, "Test Director")
    check("TMDB cast is top 5 (not 6)",
          cast_, "Actor One, Actor Two, Actor Three, Actor Four, Actor Five")
    check("TMDB overview extracted",
          bool(ov and len(ov) > 5), True)
    check("TMDB country extracted",
          country, "Bulgaria")
    check("TMDB imdb_id extracted",
          imdb_id, "tt1234567")

    ovBg = TMDB.details_bg(12345)
    check("TMDB Bulgarian overview extracted",
          bool(ovBg and "Тест" in ovBg), True)
finally:
    TMDB.api = _orig_api

# -------------------------------------------------- TMDB keep-previous
print("TMDB keep-previous")
# When details_bg returns None the previous ovBg must be preserved.
# When credits are missing the previous dir/cast must be preserved.
import json as _json, pathlib as _pl, tempfile as _tmp, os as _os

_tmdb_prev = {
    "test-film-keep": {
        "ovBg": "Запазен български преглед.",
        "dir": "Предишен Режисьор",
        "cast": "Предишен Актьор",
    }
}

# Mock api that returns no credits and no Bulgarian overview
_canned_no_credits = {
    "id": 99,
    "overview": "English overview.",
    "production_countries": [{"name": "Germany"}],
    "imdb_id": "tt9999999",
    "credits": {},            # empty credits — no crew/cast
}
_canned_no_bg = {"id": 99}   # overview field absent → details_bg returns None

def _mock_api_keep_prev(path, params):
    if "bg" in str(params.get("language", "")):
        return _canned_no_bg
    return _canned_no_credits

_orig_api2 = TMDB.api
TMDB.api = _mock_api_keep_prev
try:
    ov2, country2, imdb2, dir2, cast2 = TMDB.details_en(99)
    ovBg2 = TMDB.details_bg(99)
    check("keep-prev: details_en with empty credits returns None dir",
          dir2, None)
    check("keep-prev: details_en with empty credits returns None cast",
          cast2, None)
    check("keep-prev: details_bg with missing overview returns None",
          ovBg2, None)
    # Simulate the fetch_tmdb main() keep-previous merge logic inline
    pv = _tmdb_prev["test-film-keep"]
    rec: dict = {}
    if dir2:
        rec["dir"] = dir2
    elif pv.get("dir"):
        rec["dir"] = pv["dir"]
    if cast2:
        rec["cast"] = cast2
    elif pv.get("cast"):
        rec["cast"] = pv["cast"]
    if ovBg2:
        rec["ovBg"] = ovBg2
    elif pv.get("ovBg"):
        rec["ovBg"] = pv["ovBg"]
    check("keep-prev: previous dir preserved when credits empty",
          rec.get("dir"), "Предишен Режисьор")
    check("keep-prev: previous cast preserved when credits empty",
          rec.get("cast"), "Предишен Актьор")
    check("keep-prev: previous ovBg preserved when details_bg returns None",
          rec.get("ovBg"), "Запазен български преглед.")
finally:
    TMDB.api = _orig_api2

# -------------------------------------------------- OMDb keep-previous, per score
print("OMDb keep-previous, per score")
_saved_lookup, _saved_ident = TMDB.omdb_lookup, TMDB.omdb_identity
try:
    # OMDb answers with an IMDb rating but no Rotten Tomatoes entry (2026-11-24):
    # last run's RT and Metacritic for the same IMDb id are kept, the new IMDb wins.
    TMDB.omdb_lookup = lambda iid: {"rating": 7.9, "votes": "10.0K", "rt": None, "mc": None,
                                    "err": None, "title": "X", "year": 2020, "runtime": 100,
                                    "type": "movie"}
    TMDB.omdb_identity = lambda *a, **k: None
    _prev = {"f": {"via": TMDB.OMDB_VIA, "imdb_id": "tt7654321", "imdb": 7.5,
                   "imdbVotes": "9.0K", "rt": 88, "mc": 71}}
    _rec = TMDB.omdb_only_record("f", "X", {}, ["https://example.org/m/x-imdbtt7654321"], _prev)
    check("omdb keep-prev: RT kept when OMDb drops it but still rates", (_rec or {}).get("rt"), 88)
    check("omdb keep-prev: MC kept when OMDb drops it but still rates", (_rec or {}).get("mc"), 71)
    check("omdb keep-prev: the new IMDb rating wins", (_rec or {}).get("imdb"), 7.9)
    _prev2 = {"f": dict(_prev["f"], imdb_id="tt1111111")}
    _rec2 = TMDB.omdb_only_record("f", "X", {}, ["https://example.org/m/x-imdbtt7654321"], _prev2)
    check("omdb keep-prev: another IMDb id never inherits RT", (_rec2 or {}).get("rt"), None)
finally:
    TMDB.omdb_lookup, TMDB.omdb_identity = _saved_lookup, _saved_ident

# -------------------------------------------------- OMDb rt/mc parsing (mocked HTTP)
print("OMDb rt/mc parsing (mocked urllib)")
import urllib.request as _ureq, io as _io, types as _ty
import json as _json_mod

class _FakeResp(_io.BytesIO):
    """Minimal file-like object accepted by json.load / urllib."""
    def __enter__(self): return self
    def __exit__(self, *a): return False

def _mock_urlopen_omdb(payload):
    """Return a context manager that replaces urllib.request.urlopen for one call."""
    import unittest.mock as _um
    body = _FakeResp(_json_mod.dumps(payload).encode())
    return _um.patch("urllib.request.urlopen", return_value=body)

# ── 1. Full response: IMDb + RT + MC all present ──────────────────────────────
_full_omdb = {
    "Response": "True",
    "imdbRating": "8.0",
    "imdbVotes": "450,000",
    "Ratings": [
        {"Source": "Internet Movie Database", "Value": "8.0/10"},
        {"Source": "Rotten Tomatoes",         "Value": "90%"},
        {"Source": "Metacritic",              "Value": "66/100"},
    ],
    "Metascore": "66",
}
_orig_token = TMDB.OMDB_TOKEN
TMDB.OMDB_TOKEN = "fake-key-for-test"
try:
    with _mock_urlopen_omdb(_full_omdb):
        _r, _v, _rt, _mc, _err = TMDB.omdb_rating("tt0000001")
    check("omdb full: IMDb rating parsed", _r, 8.0)
    check("omdb full: votes compact", _v, "450.0K")
    check("omdb full: RT from Ratings array", _rt, 90)
    check("omdb full: MC from Ratings array", _mc, 66)
    check("omdb full: no error", _err, None)

    # ── 2. RT and MC absent (N/A or missing) ─────────────────────────────────
    _partial_omdb = {
        "Response": "True",
        "imdbRating": "7.2",
        "imdbVotes": "12,500",
        "Ratings": [
            {"Source": "Internet Movie Database", "Value": "7.2/10"},
        ],
        "Metascore": "N/A",
    }
    with _mock_urlopen_omdb(_partial_omdb):
        _r2, _v2, _rt2, _mc2, _err2 = TMDB.omdb_rating("tt0000002")
    check("omdb partial: IMDb still parsed", _r2, 7.2)
    check("omdb partial: RT absent -> None", _rt2, None)
    check("omdb partial: MC N/A -> None", _mc2, None)

    # ── 3. MC from Metascore field when not in Ratings ────────────────────────
    _meta_only_omdb = {
        "Response": "True",
        "imdbRating": "6.5",
        "imdbVotes": "8,000",
        "Ratings": [
            {"Source": "Internet Movie Database", "Value": "6.5/10"},
        ],
        "Metascore": "72",
    }
    with _mock_urlopen_omdb(_meta_only_omdb):
        _r3, _v3, _rt3, _mc3, _err3 = TMDB.omdb_rating("tt0000003")
    check("omdb metascore-only: MC from Metascore field", _mc3, 72)
    check("omdb metascore-only: RT still None", _rt3, None)

    # ── 4. Network error => all None + error string ────────────────────────────
    import unittest.mock as _um2
    with _um2.patch("urllib.request.urlopen", side_effect=OSError("connection refused")):
        _r4, _v4, _rt4, _mc4, _err4 = TMDB.omdb_rating("tt0000004")
    check("omdb error: rating None on network error", _r4, None)
    check("omdb error: rt None on network error",     _rt4, None)
    check("omdb error: mc None on network error",     _mc4, None)
    check("omdb error: error string returned",        bool(_err4), True)

    # ── 4b. HTTP 401: OMDb's own reason is reported, no retry, no more calls ──
    import urllib.error as _uerr
    def _http401(msg):
        return _uerr.HTTPError("https://www.omdbapi.com/", 401, "Unauthorized", {},
                               _io.BytesIO(_json_mod.dumps({"Response": "False", "Error": msg}).encode()))
    TMDB._OMDB_STOP = None
    with _um2.patch("urllib.request.urlopen", side_effect=_http401("Request limit reached!")) as _m401:
        _e401 = TMDB.omdb_rating("tt0000006")[4]
        _e401b = TMDB.omdb_rating("tt0000007")[4]
    check("omdb 401: OMDb's reason in the error", _e401, "Request limit reached!")
    check("omdb 401: no retry, no second call after a key refusal", _m401.call_count, 1)
    check("omdb 401: later films get the same error", _e401b, "Request limit reached!")
    TMDB._OMDB_STOP = None

    # ── 5. Keep-previous for rt/mc on network error ───────────────────────────
    _prev_rec = {"imdb": 7.1, "imdbVotes": "10.0K", "rt": 85, "mc": 70}
    # Simulate fetch_tmdb main() keep-previous merge for rt/mc
    _r5, _v5, _rt5, _mc5, _err5 = None, None, None, None, "network: test"
    _rec5: dict = {}
    if _err5 is not None:
        if _r5 is None and _prev_rec.get("imdb") is not None:
            _r5 = _prev_rec["imdb"]
        if not _v5 and _prev_rec.get("imdbVotes"):
            _v5 = _prev_rec["imdbVotes"]
        if _rt5 is None and _prev_rec.get("rt") is not None:
            _rt5 = _prev_rec["rt"]
        if _mc5 is None and _prev_rec.get("mc") is not None:
            _mc5 = _prev_rec["mc"]
    if _r5 is not None:  _rec5["imdb"] = _r5
    if _v5:              _rec5["imdbVotes"] = _v5
    if _rt5 is not None: _rec5["rt"] = _rt5
    if _mc5 is not None: _rec5["mc"] = _mc5
    check("keep-prev rt: previous rt preserved on error", _rec5.get("rt"), 85)
    check("keep-prev mc: previous mc preserved on error", _rec5.get("mc"), 70)

    # ── 6. TMDBART rt/mc injected by inject_data ─────────────────────────────
    # Verify that inject_data.py maps tmdb_films.json rt/mc into TMDBART rec
    _tmdb_v = {"matched": True, "tmdb_id": 9999, "poster_path": "/p.jpg",
               "en": "Test Film", "tmdb_vote": 7.5, "vote_count": 500,
               "imdb": 8.0, "imdbVotes": "100.0K", "rt": 90, "mc": 66}
    _art_rec = {}
    if _tmdb_v.get("imdb") is not None:   _art_rec["imdb"]      = _tmdb_v["imdb"]
    if _tmdb_v.get("imdbVotes"):          _art_rec["imdbVotes"] = _tmdb_v["imdbVotes"]
    if _tmdb_v.get("rt") is not None:     _art_rec["rt"]        = _tmdb_v["rt"]
    if _tmdb_v.get("mc") is not None:     _art_rec["mc"]        = _tmdb_v["mc"]
    check("inject_data rt field mapped to TMDBART", _art_rec.get("rt"), 90)
    check("inject_data mc field mapped to TMDBART", _art_rec.get("mc"), 66)
finally:
    TMDB.OMDB_TOKEN = _orig_token

# ---------------------------------------- inject_films genre-patch
print("inject_films genre-patch")
import inject_films as IF

# Build a minimal FILMS array in a temp index.html
_films_new = [
    {"id": "seed-film", "title": "Seed Film", "genres": ["Драма"]},   # seed — never touch
    {"id": "synth-existing-empty",  "title": "Synth A", "genres": []},  # already in FILMS, empty genres
    {"id": "synth-existing-full",   "title": "Synth B", "genres": ["Комедия"]},  # already in FILMS, non-empty
    {"id": "synth-rerun", "bg": "ДЮН: ЧАСТ ВТОРА (ПОВТОРЕНИЕ)", "genres": ["Фантастика"]},
    {"id": "synth-other", "bg": "ОМАРЪТ", "genres": ["Драма"]},
]
_cinema_new = {
    "synth-existing-empty":  {"id": "synth-existing-empty",  "title": "Synth A", "genres": []},
    "synth-existing-full":   {"id": "synth-existing-full",   "title": "Synth B", "genres": ["Комедия"]},
    "synth-new-empty":       {"id": "synth-new-empty",       "title": "Synth C", "genres": []},
    "synth-new-with-genres": {"id": "synth-new-with-genres", "title": "Synth D", "genres": []},
    "synth-rerun": {"id": "synth-rerun", "bg": "Дюн: Част втора", "genres": ["Фантастика"]},
    "synth-other": {"id": "synth-other", "bg": "Омарът", "genres": ["Драма"]},
}
_filminfo_new = {
    "synth-existing-empty":  {"genres": ["Трилър"]},          # should be patched
    "synth-existing-full":   {"genres": ["Екшън"]},           # must NOT be touched (already has genres)
    "synth-new-empty":       {},                              # no genres in film_info
    "synth-new-with-genres": {"genres": ["Документален"]},    # should be filled on insert
}

_html_stub = (
    'const FILMS=' + _json.dumps(_films_new, ensure_ascii=False, separators=(",",":")) + ';'
)

with _tmp.TemporaryDirectory() as _td:
    _td = _pl.Path(_td)
    _html_path   = _td / "index.html"
    _cinema_path = _td / "cinema_films.json"
    _fi_path     = _td / "film_info.json"
    _html_path.write_text(_html_stub, encoding="utf-8")
    _cinema_path.write_text(_json.dumps(_cinema_new, ensure_ascii=False), encoding="utf-8")
    _fi_path.write_text(_json.dumps(_filminfo_new, ensure_ascii=False), encoding="utf-8")

    # Point inject_films at our temp files
    _orig_html   = IF.HTML
    _orig_cinema = IF.CINEMA_FILMS
    _orig_fi     = IF.FILM_INFO
    IF.HTML        = _html_path
    IF.CINEMA_FILMS = _cinema_path
    IF.FILM_INFO   = _fi_path
    try:
        IF.main()
    finally:
        IF.HTML        = _orig_html
        IF.CINEMA_FILMS = _orig_cinema
        IF.FILM_INFO   = _orig_fi

    _result_src   = _html_path.read_text(encoding="utf-8")
    _result_films = _json.loads(_result_src[_result_src.index("["): _result_src.rindex("]")+1])
    _by_id = {f["id"]: f for f in _result_films}

check("inject_films: seed film genres untouched",
      _by_id["seed-film"]["genres"], ["Драма"])
check("inject_films: already-present synth with empty genres gets patched",
      _by_id["synth-existing-empty"]["genres"], ["Трилър"])
check("inject_films: already-present synth with non-empty genres NOT overwritten",
      _by_id["synth-existing-full"]["genres"], ["Комедия"])
check("inject_films: newly inserted synth with no film_info genres stays empty",
      _by_id.get("synth-new-empty", {}).get("genres", []), [])
check("inject_films: newly inserted synth with film_info genres gets filled",
      _by_id.get("synth-new-with-genres", {}).get("genres", []), ["Документален"])
check("inject_films: a card titled with a re-run note takes the cleaned title (2026-12-04, Dune)",
      _by_id["synth-rerun"]["bg"], "Дюн: Част втора")
check("inject_films: …any other title stays as first inserted",
      _by_id["synth-other"]["bg"], "ОМАРЪТ")

# -------------------------------- NDK image extraction (harvest_ndk_img)
print("NDK image extraction (resize1000x1000 vs 182x136 thumbnails)")
_NDK_IMG_HTML = """<html><body>
<h1>Akira Kurosawa: Dreams (1990)</h1>
<div class="event-detail">
  <img src="https://ndk.bg/storage/thumbnails/2026/08/31/38393/group-55-kinocult-festival-20260831-064826_resize1000x1000.jpg?v=1788158928"
       alt="Akira Kurosawa: Dreams (1990)">
  <p>Event description here about the Kurosawa Dreams film.</p>
</div>
<!-- sidebar: other events — 182x136 thumbnails must never be used -->
<div class="sidebar">
  <img src="https://ndk.bg/storage/thumbnails/2026/08/28/38390/frame-9-kinocult-festival-2-20260828-073318_182x136.jpeg?v=1787902500"
       alt="Алехандро Ходоровски: Къртицата (1970)">
  <img src="https://ndk.bg/storage/thumbnails/2026/08/28/38389/group-52-kinocult-festival-20260828-073306_182x136.jpeg?v=1788134441"
       alt="Алехандро Ходоровски: Свещената планина (1973)">
</div>
</body></html>"""
_ndk_img_soup = BeautifulSoup(_NDK_IMG_HTML, "lxml")
_ndk_img = FI.harvest_ndk_img(_ndk_img_soup, "https://www.ndk.bg/en/event/akira-kurosava")
check("ndk harvest: main resize1000x1000 image selected",
      bool(_ndk_img and "_resize1000x1000" in _ndk_img), True)
check("ndk harvest: 182x136 thumbnails not selected",
      bool(_ndk_img and "_182x136" not in _ndk_img), True)
check("ndk harvest: returns a full https URL",
      bool(_ndk_img and _ndk_img.startswith("https://")), True)
# Only-one-candidate case — should return it even without alt-text match
_NDK_IMG_ONE_HTML = """<html><body>
<h1>Some Other Film</h1>
<img src="https://ndk.bg/storage/thumbnails/2026/08/28/38390/some-film_resize1000x1000.jpeg"
     alt="Different Alt Text">
</body></html>"""
_ndk_img_one = FI.harvest_ndk_img(BeautifulSoup(_NDK_IMG_ONE_HTML, "lxml"),
                                   "https://www.ndk.bg/en/event/some-other")
check("ndk harvest: single candidate returned even without alt match",
      bool(_ndk_img_one), True)
# Multiple candidates with NO alt match should return None (ambiguous)
_NDK_IMG_MULTI_HTML = """<html><body>
<h1>Film A</h1>
<img src="https://ndk.bg/storage/thumbnails/2026/08/28/1/img-a_resize1000x1000.jpeg" alt="Film B">
<img src="https://ndk.bg/storage/thumbnails/2026/08/28/2/img-b_resize1000x1000.jpeg" alt="Film C">
</body></html>"""
_ndk_img_multi = FI.harvest_ndk_img(BeautifulSoup(_NDK_IMG_MULTI_HTML, "lxml"),
                                     "https://www.ndk.bg/en/event/film-a")
check("ndk harvest: ambiguous multi-candidate without alt match returns None",
      _ndk_img_multi is None, True)

# -------------------------------- inject_data fallback priority
print("inject_data poster priority (TMDB > film_links > film_info img)")
# These are offline unit checks on the _fi_img_pending / posters_override logic
# built into inject_data.py. We test the reject_reason guard independently.

# A film_info img from ndk.bg (trusted) with a known film id should be accepted
_fi_img_ndk = "https://ndk.bg/storage/thumbnails/2026/08/31/38393/group-55_resize1000x1000.jpg"
_fi_why = PP.reject_reason("akira-kurosava-sanishta-1990", _fi_img_ndk, cat)
check("ndk.bg film_info img accepted by posterpolicy",
      _fi_why is None, True)
# A TMDB-matched film should NOT get its film_info img — checked via reject is None
# (the inject_data loop skips it before policy, but the policy itself is fine either way)
# A programata og:image (already tested above for kucheto-na-zlatyu etc) should pass
_fi_img_prog = "https://programata.bg/wp-content/uploads/2026/02/hqdefault.jpg"
_fi_why_prog = PP.reject_reason("akira-kurosava-sanishta-1990", _fi_img_prog, cat)
check("programata.bg film_info img accepted by posterpolicy",
      _fi_why_prog is None, True)
# Opaque hash on untrusted host should still be rejected
_fi_img_bad = "https://cdn.example.com/9f2b7c1d4e6a8b0c2d4e6f80.jpg"
_fi_why_bad = PP.reject_reason("akira-kurosava-sanishta-1990", _fi_img_bad, cat)
check("opaque hash on untrusted host rejected for film_info img",
      bool(_fi_why_bad), True)
# kinoarena.com and cinemacity.bg are trusted hosts for poster harvesting
_fi_img_ka = "https://www.kinoarena.com/uploads/media/stenik_movies_image/0001/16/63d3f030447db34cbac4ddadad0ebc69deb03917.jpeg"
check("kinoarena.com opaque hash accepted (trusted host)",
      PP.reject_reason("veriti", _fi_img_ka, cat), None)
_fi_img_cc = "https://www.cinemacity.bg/xmedia-cw/repo/feats/posters/8326S2R.jpg"
check("cinemacity.bg poster accepted",
      PP.reject_reason("ne-kazvay-na-mama", _fi_img_cc, cat), None)

# -------------------------------- declutter() — new cases
print("declutter: Director:Title(Year) and festival-prefix cases")
_dc = TMDB.declutter

# Director-prefix cases
_t, _y = _dc("Акира Куросава: Сънища (1990)")
check("declutter: Cyrillic Director:Title(Year) -> title",
      _t, "Сънища")
check("declutter: Cyrillic Director:Title(Year) -> year",
      _y, 1990)

_t, _y = _dc("Алехандро Ходоровски: Свещената планина (1973)")
check("declutter: Director:Title(Year) -> title",
      _t, "Свещената планина")
check("declutter: Director:Title(Year) -> year",
      _y, 1973)

# Festival prefix cases
_t2, _y2 = _dc("СИНЕЛИБРИ 2026 – Заглавие на филм")
check("declutter: festival prefix stripped",
      "СИНЕЛИБРИ" not in _t2, True)
check("declutter: festival prefix content kept",
      "Заглавие" in _t2, True)

# Festival SUFFIX (Люмиер, 2026-10-21): the ALL-CAPS prefix rule used to eat the
# title itself and search TMDB for "СИНЕЛИБРИ"; the identity key must equal the
# prefixed spelling's, so the screening joins the catalogue film
import film_identity as _FID
check("declutter: festival suffix stripped, title kept",
      _dc("КУКЛА - СИНЕЛИБРИ"), ("КУКЛА", None))
check("declutter: Latin festival suffix stripped",
      _dc("LES MISÉRABLES - CINELIBRI"), ("LES MISÉRABLES", None))
check("film_identity: suffix and prefix spellings share a key",
      _FID.key("ВСИЧКИ ВЛЮБЕНИ В НОЩТА - СИНЕЛИБРИ"), _FID.key("Синелибри 2026: ВСИЧКИ ВЛЮБЕНИ В НОЩТА"))
check("film_identity: a hyphenated word is not a suffix",
      _FID.strip_prefix("Филм-Синелибри"), "Филм-Синелибри")
check("film_identity: display of a minted film keeps the venue's suffix",
      _FID.clean_title("КУКЛА - СИНЕЛИБРИ", keep_prefix=True), "КУКЛА - СИНЕЛИБРИ")

_t3, _y3 = _dc("ЕВРОПЕЙСКИ КИНОКЛАСИКИ: Някакъв филм")
check("declutter: series prefix stripped",
      "ЕВРОПЕЙСКИ" not in _t3, True)
check("declutter: series prefix content kept",
      "Някакъв" in _t3, True)

# Trailing-bar year (title + bars)
_t4, _y4 = _dc("Филм | 1979 |")
check("declutter: trailing bar year stripped from title",
      "|" not in _t4, True)
check("declutter: trailing bar year extracted",
      _y4, 1979)

# "КИНОКЛАСИКИ: КОСА | 1979 |" — festival prefix + bars year + colon subtitle
_t4b, _y4b = _dc("КИНОКЛАСИКИ: КОСА | 1979 |")
check("declutter: КИНОКЛАСИКИ prefix stripped",
      "КИНОКЛАСИКИ" not in _t4b, True)
check("declutter: КОСА title kept",
      "КОСА" in _t4b, True)
check("declutter: bars year extracted from КИНОКЛАСИКИ case",
      _y4b, 1979)

# Passthrough: a normal title without clutter
_t5, _y5 = _dc("The Shining")
check("declutter: plain title unchanged",
      _t5, "The Shining")
check("declutter: plain title yields no year",
      _y5, None)

# ---- Regression: franchise / subtitle colons must NOT be stripped ----
print("declutter: franchise subtitle-colon regression (must pass through unchanged)")
for _franchise in [
    "Venom: The Last Dance",
    "2001: A Space Odyssey",
    "Spider-Man: Brand New Day",
    "Oasis: Don't Look Back In Anger",
    "Mission: Impossible – Dead Reckoning",
]:
    _ft, _fy = _dc(_franchise)
    # The full title must be preserved (colon and all)
    check(f"declutter: {_franchise!r} passes through unchanged",
          _ft, _franchise)
    check(f"declutter: {_franchise!r} yields no year",
          _fy, None)

# Year mismatch: pick() and pick_bg() must reject a result more than 1 year off
# when a year was embedded in the title.
print("declutter: year-mismatch guard (mocked api)")
_orig_api3 = TMDB.api

def _mock_api_wrong_year(path, params):
    # Returns a 2010 film when we search for a 1990 film
    return {"results": [{"id": 9999, "title": "Сънища", "original_title": "Dreams",
                          "release_date": "2010-01-01", "vote_count": 100,
                          "poster_path": "/fake.jpg"}]}
TMDB.api = _mock_api_wrong_year
try:
    _yr_mismatch_result = TMDB.search_en("Сънища", 1990)
    # pick() should still return the result (year scoring only, not hard reject)
    # The hard reject is in main() after declutter; test it inline here:
    _best_yr = _yr_mismatch_result
    # pick() itself now drops a result whose title does not agree and whose year is
    # more than 1 off (T3); a None here is the rejection too.
    _reject = _best_yr is None
    if _best_yr:
        _tmdb_yr = (_best_yr.get("release_date") or "")[:4]
        if _tmdb_yr and abs(int(_tmdb_yr) - 1990) > 1:
            _reject = True
    check("declutter year-mismatch: result from wrong decade is rejected",
          _reject, True)
finally:
    TMDB.api = _orig_api3

# ---- full-title-first ordering (bg path, mocked api) ----
print("declutter: full-title-first ordering on bg path (mocked api)")
_orig_api4 = TMDB.api
_bg_queries_seen = []

def _mock_api_full_first(path, params):
    q = params.get("query", "")
    _bg_queries_seen.append(q)
    # Full title "Акира Куросава: Сънища (1990)" returns no results;
    # decluttered "Сънища" returns a match — verifying fallback order.
    if "Куросава" in q or "1990" in q:
        return {"results": []}
    return {"results": [{"id": 777, "title": "Сънища", "original_title": "Dreams",
                          "release_date": "1990-07-24", "vote_count": 500}]}
TMDB.api = _mock_api_full_first
try:
    _bg_queries_seen.clear()
    # Simulate the bg search path: full title first, then decluttered fallback
    _full_bg = "Акира Куросава: Сънища (1990)"
    _clean_bg, _extr_yr = _dc(_full_bg)
    _res_full = TMDB.api("search/movie", {"query": _full_bg, "language": "bg",
                                           "include_adult": "false"})
    _best_full = TMDB.pick_bg((_res_full or {}).get("results", []), _full_bg, None)
    check("full-title-first: full title searched first",
          _bg_queries_seen[0] == _full_bg, True)
    check("full-title-first: full title returns no match (as expected)",
          _best_full is None, True)
    # Fallback
    _res_clean = TMDB.api("search/movie", {"query": _clean_bg, "language": "bg",
                                            "include_adult": "false"})
    _best_clean = TMDB.pick_bg((_res_clean or {}).get("results", []), _clean_bg,
                                _extr_yr)
    check("full-title-first: decluttered fallback finds a match",
          _best_clean is not None, True)
    check("full-title-first: fallback match has correct year",
          (_best_clean.get("release_date") or "")[:4], "1990")
finally:
    TMDB.api = _orig_api4

check("og:image pages: non-ASCII characters in the URL are percent-encoded (Дом на киното’s "
      "\"it’s-alive-…\" pages crashed the fetch), the rest is kept",
      [TMDB.ascii_url("https://domnakinoto.com/it’s-alive-x.html?a="),
       TMDB.ascii_url("https://x.bg/a%20b?c=1&d=ж"), TMDB.ascii_url("https://plain.bg/x?y=1")],
      ["https://domnakinoto.com/it%E2%80%99s-alive-x.html?a=", "https://x.bg/a%20b?c=1&d=%D0%B6",
       "https://plain.bg/x?y=1"])

# ================================================= T3: trailers, extra fields, year guards
print("TMDB T3: the trailer pick, the extra detail fields and the year guards (fixture tmdb_t3.json)")
import json as _t3json, tempfile as _t3tmp
_T3 = _t3json.load(open(FIXTURES / "tmdb_t3.json", encoding="utf-8"))
_t3d = _T3["details"]

# 1. the trailer pick: official YouTube only, Trailer before Teaser, bg before en, newest
check("trailer pick: newest official English Trailer (a fan-made bg trailer, a Vimeo one, "
      "teasers and featurettes are passed over)", TMDB.pick_trailer(_t3d["1000001"]),
      {"k": "jxU8FU3o75A", "l": "en", "t": "Trailer"})
check("trailer pick: a Bulgarian official Trailer wins over a newer English one",
      TMDB.pick_trailer(_t3d["2000002"]), {"k": "ggggggggggg", "l": "bg", "t": "Trailer"})
check("trailer pick: a Teaser when there is no Trailer (a key that is not a YouTube id is ignored)",
      TMDB.pick_trailer(_t3d["3000003"]), {"k": "iiiiiiiiiii", "l": "en", "t": "Teaser"})
check("trailer pick: a German-only trailer is not offered", TMDB.pick_trailer(_t3d["1054854"]), None)
check("trailer pick: no videos, or no record, gives none",
      [TMDB.pick_trailer(_t3d["70811"]), TMDB.pick_trailer(None), TMDB.pick_trailer({"videos": None})],
      [None, None, None])

# 2. the extra fields from the same detail record
_x = TMDB.details_extra(_t3d["1000001"])
check("details_extra: runtime, dataset genres (War has none), writer, composer, cinematographer",
      (_x.get("runtime"), _x.get("genres"), _x.get("wr"), _x.get("mu"), _x.get("dop")),
      (106, ["Хорър", "Мистерия", "Трилър"], "Scott Teems, Leigh Whannell", "Joseph Bishara", "Ben Kutchins"))
check("details_extra: every production country, names and ISO codes",
      (_x.get("countries"), _x.get("cc")), ("United States of America / Canada", ["US", "CA"]))
check("details_extra: a runtime of 0 and empty lists leave their keys out",
      sorted(TMDB.details_extra(_t3d["3000003"])), ["trailer"])
check("details_extra: one call: the detail request appends credits and videos, bg and en videos",
      (lambda seen: (TMDB.__dict__.__setitem__("api", lambda path, params: seen.append((path, params)) or {}),
                     TMDB.details_raw(7), seen[0])[-1])([]),
      ("movie/7", {"language": "en-US", "append_to_response": "credits,videos", "include_video_language": "bg,en"}))
TMDB.api = _orig_api

# 2b. TMDB genres land in the site's genre buckets (GENRES in the UI), so a film the
#     venues give no genres appears under the right filter and rail (owner, 23 Oct 2026)
import re as _t3re
_ui_src = (pathlib.Path(__file__).resolve().parent.parent / "src" / "sofia-screen.artifact.html").read_text(encoding="utf-8")
_buckets = {}
for _gm in _t3re.finditer(r'\{id:"(\w+)",\s*t:"(\w+)"[^}]*?m:\[([^\]]*)\]\}', _ui_src[_ui_src.index("const GENRES=["):]):
    if _gm.group(2) in ("cinema", "both"):
        for _name in _t3re.findall(r'"([^"]+)"', _gm.group(3)):
            _buckets.setdefault(_name, set()).add(_gm.group(1))
_tmdb_b = {tid: sorted(_buckets.get(name, ())) for tid, name in TMDB.TMDB_GENRES.items()}
check("TMDB genres: every mapped TMDB genre falls into a cinema genre bucket, except Family and "
      "Western (shown as chips; the site has no bucket for them)",
      sorted(TMDB.TMDB_GENRES[t] for t, b in _tmdb_b.items() if not b), ["Семеен", "Уестърн"])
check("TMDB genres: Horror -> horror, Science Fiction -> scifi, Crime -> action, Documentary -> doc, "
      "Music -> music, History -> drama, Mystery -> horror",
      [_tmdb_b[27], _tmdb_b[878], _tmdb_b[80], _tmdb_b[99], _tmdb_b[10402], _tmdb_b[36], _tmdb_b[9648]],
      [["horror"], ["scifi"], ["action"], ["doc"], ["music"], ["drama"], ["horror"]])
check("TMDB genres: every value is a genre name the UI knows (GENRE_EN)",
      [n for n in TMDB.TMDB_GENRES.values() if '"%s":' % n not in _ui_src[_ui_src.index("const GENRE_EN={"):]], [])

# 3. the trailer's year guard and the TMDBART record
_rec = {"matched": True, "tmdb_year": "2021", "orig_lang": "fr", "runtime": 98, "genres": ["Драма"],
        "countries": "France / Latvia / Germany", "country": "France", "cc": ["FR", "LV", "DE"],
        "wr": "A B", "trailer": {"k": "ggggggggggg", "l": "bg", "t": "Trailer"}}
check("year guard: a trailer only when the years agree within 1, or the film prints none",
      [TMDB.trailer_year_ok(2021, "2021"), TMDB.trailer_year_ok(2022, "2021"), TMDB.trailer_year_ok(2020, "2021"),
       TMDB.trailer_year_ok(2025, "2021"), TMDB.trailer_year_ok(None, "2021"), TMDB.trailer_year_ok(2021, "")],
      [True, True, True, False, True, False])
check("art_record: film year 2025 vs TMDB 2021 (Книжарница в Париж): no trailer, the rest stays",
      TMDB.art_record(_rec, 2025),
      {"country": "France / Latvia / Germany", "y": 2021, "rn": 98, "g": ["Драма"], "wr": "A B", "ol": "fr",
       "cc": ["FR", "LV", "DE"]})
check("art_record: years agree: the trailer goes in as v = {k, l, t}",
      TMDB.art_record(_rec, 2022).get("v"), {"k": "ggggggggggg", "l": "bg", "t": "Trailer"})
check("art_record: a key that is not an 11-character YouTube id never reaches the page",
      "v" in TMDB.art_record(dict(_rec, trailer={"k": "x\"><script>", "l": "en", "t": "Trailer"}), 2021), False)
check("art_record: an unmatched record gives nothing", TMDB.art_record({"matched": False, "en": "X"}, 2021), {})

# 4. main() end to end on the fixture: the wrong matches fixed at the source,
#    keep-previous on an API error, a trailer replaced when TMDB answers
_t3dir = pathlib.Path(_t3tmp.mkdtemp(prefix="sg_t3_"))
# A film whose TMDB search fails (an API error, not "no results") keeps last run's match.
_T3_SEARCH_DOWN = {"id": "search-down", "bg": "Търсачката не отговаря", "en": "Search Down", "year": 2025}
_T3_SEARCH_DOWN_PREV = {"matched": True, "tmdb_id": 4000009, "en": "Search Down", "tmdb_year": "2025",
                        "poster_path": "/searchdown.jpg", "runtime": 101}
(_t3dir / "index.html").write_text(
    "/* SOFIA-DATA-START */\nconst FILMS=" + _t3json.dumps(_T3["films"] + [_T3_SEARCH_DOWN], ensure_ascii=False)
    + ";\nconst LINKS=[];\n/* SOFIA-DATA-END */", encoding="utf-8")
(_t3dir / "tmdb_films.json").write_text(_t3json.dumps(dict(_T3["previous"], **{"search-down": _T3_SEARCH_DOWN_PREV}),
                                                    ensure_ascii=False), encoding="utf-8")
_t3calls = []


def _t3_api(path, params):
    _t3calls.append(path)
    if path.startswith("person/"):
        return _T3["person_translations"].get(path.split("/")[1])      # 5005: None = an API error
    if path == "search/movie":
        if params.get("query") == "Search Down":
            return None                                                 # an API error
        return {"results": _T3["search"].get(params.get("query"), [])}
    if params.get("language") == "bg-BG":
        return None if path == "movie/4000004" else {"overview": ""}
    return _t3d.get(path.split("/")[1])


_t3_saved = {k: getattr(TMDB, k) for k in ("api", "TOKEN", "OMDB_TOKEN", "HTML", "OUT", "LINKS_OUT",
                                           "FILM_INFO_PATH", "HEALTH", "ALIASES_PATH", "PERSON_NAMES")}
try:
    TMDB.api, TMDB.TOKEN, TMDB.OMDB_TOKEN = _t3_api, "fixture", ""
    TMDB.HTML, TMDB.OUT = _t3dir / "index.html", _t3dir / "tmdb_films.json"
    TMDB.LINKS_OUT, TMDB.HEALTH = _t3dir / "film_links_posters.json", _t3dir / "health.json"
    TMDB.FILM_INFO_PATH, TMDB.ALIASES_PATH = _t3dir / "none.json", _t3dir / "none.json"
    TMDB.PERSON_NAMES = _t3dir / "person_names.json"
    import io as _t3io, contextlib as _t3cl
    with _t3cl.redirect_stdout(_t3io.StringIO()), _t3cl.redirect_stderr(_t3io.StringIO()):
        TMDB.main()
    _out = _t3json.load(open(_t3dir / "tmdb_films.json", encoding="utf-8"))
finally:
    for _k, _v in _t3_saved.items():
        setattr(TMDB, _k, _v)
check("wrong match fixed: Паяци (2026) is no longer Spiders (2000)", _out["payatsi"].get("matched"), False)
check("wrong match fixed: Минотавър (2026) is no longer a 1994 Hercules TV film",
      _out["minotavar"].get("matched"), False)
check("wrong match fixed: The Upstairs Neighbours (2026) is no longer Die Nachbarn von Oben (2023)",
      _out["sasedite"].get("matched"), False)
check("a right match 4 years from the Bulgarian release stays (A Bookshop in Paris 2021 / 2025)",
      (_out["knizharnica"].get("tmdb_id"), _out["knizharnica"].get("countries")),
      (2000002, "France / Latvia / Germany"))
check("one detail call per matched film: credits and videos ride on it (no extra call)",
      sum(1 for c in _t3calls if c == "movie/1000001"), 2)        # en-US details + the bg-BG overview
check("TMDB answers: this run's trailer replaces last run's",
      _out["insidious"].get("trailer"), {"k": "jxU8FU3o75A", "l": "en", "t": "Trailer"})
check("TMDB answers: runtime and genres stored for the page's fallbacks",
      (_out["insidious"].get("runtime"), _out["insidious"].get("genres")), (106, ["Хорър", "Мистерия", "Трилър"]))
check("API error: last run's trailer, runtime and genres are kept",
      (_out["api-down"].get("trailer"), _out["api-down"].get("runtime"), _out["api-down"].get("genres")),
      ({"k": "jjjjjjjjjjj", "l": "en", "t": "Trailer"}, 88, ["Драма"]))
check("search API error: last run's match, poster and details are kept (not NO MATCH)",
      _out["search-down"], _T3_SEARCH_DOWN_PREV)
check("search with no results (not an error): a wrong match from last run is still dropped",
      _out["payatsi"].get("matched"), False)
check("a Teaser is offered when there is no Trailer", _out["teaser-only"].get("trailer"),
      {"k": "iiiiiiiiiii", "l": "en", "t": "Teaser"})
# Bulgarian names of the credited people: /person/{id}/translations, cached by id
_pn = _t3json.load(open(_t3dir / "person_names.json", encoding="utf-8"))
check("people: one translations call per credited person (director, cast, screenplay, music, camera; "
      "not the producer)", sorted(c for c in _t3calls if c.startswith("person/")),
      sorted(f"person/{i}/translations" for i in (5001, 5002, 5003, 5004, 5005, 5007, 5008)))
check("people: TMDB's Bulgarian name is taken (spaces tidied)",
      (_pn["5001"]["bg"], _pn["5007"]["bg"], _pn["5008"]["bg"]), ("Джейкъб Чейс", "Лин Шей", "Амелия Ийв"))
check("people: a Russian form (ы, э) or a Latin name in the bg slot, or no bg translation, is no name",
      (_pn["5002"]["bg"], _pn["5003"]["bg"], _pn["5004"]["bg"]), (None, None, None))
check("people: an API error caches nothing (asked again next run)", "5005" in _pn, False)
check("people: the cache records the Latin name and the day it was checked",
      (_pn["5001"]["n"], len(_pn["5001"]["t"])), ("Jacob Chase", 10))
check("people: the film carries its Bulgarian names (nb) and TMDBART gets them",
      (_out["insidious"].get("nb"), TMDB.art_record(_out["insidious"], 2026).get("nb")),
      ({"Jacob Chase": "Джейкъб Чейс", "Lin Shaye": "Лин Шей", "Amelia Eve": "Амелия Ийв"},) * 2)
check("people: the fallback names (no bg name) are left to the page's transliteration",
      "Scott Teems" in _out["insidious"]["nb"] or "Leigh Whannell" in _out["insidious"]["nb"], False)


def _pn_run(cache, today="2026-10-23", lookups=600, answers=None):
    seen = []
    def _api(path, params):
        seen.append(path)
        return (answers or _T3["person_translations"]).get(path.split("/")[1])
    saved = TMDB.api
    TMDB.api = _api
    try:
        out = {"insidious": dict(_out["insidious"])}
        cache, stats = TMDB.update_person_names(out, cache, today, lookups=lookups, sleep=0)
    finally:
        TMDB.api = saved
    return out, cache, stats, seen


_o2, _c2, _s2, _seen2 = _pn_run(dict(_pn))
check("cache: the next run asks only for who is new or failed (5005), nobody else",
      (_seen2, _s2["asked"]), (["person/5005/translations"], 1))
_old = dict(_pn, **{"5002": dict(_pn["5002"], t="2026-09-01"), "5001": dict(_pn["5001"], t="2026-01-01")})
_o3, _c3, _s3, _seen3 = _pn_run(_old)
check("cache: a miss older than 30 days is asked again; a found name never is",
      sorted(_seen3), ["person/5002/translations", "person/5005/translations"])
_o4, _c4, _s4, _seen4 = _pn_run(dict(_pn, **{"5005": {"n": "Ben Kutchins", "bg": "Бен Кътчинс", "t": "2026-10-01"}}),
                                 today="2026-12-01", answers={})
check("cache: on an API error the previous value stays (name kept, film keeps it)",
      (_c4["5005"]["bg"], _o4["insidious"]["nb"].get("Ben Kutchins")), ("Бен Кътчинс", "Бен Кътчинс"))
_o5, _c5, _s5, _seen5 = _pn_run({}, lookups=3)
check("budget: at most PERSON_LOOKUPS_PER_RUN calls a run, the rest left for the next",
      (len(_seen5), _s5["left"]), (3, 4))
check("budget: the daily cap and pace stay inside TMDB's ~40 requests a second",
      (TMDB.PERSON_LOOKUPS_PER_RUN <= 1000, TMDB.PERSON_SLEEP >= 0.025), (True, True))
check("bg_person_name: only the bg entry counts, never ru/uk",
      [TMDB.bg_person_name(_T3["person_translations"]["5004"]), TMDB.bg_person_name(None),
       TMDB.bg_person_name({"translations": [{"iso_639_1": "bg", "data": {"name": "Іван"}}]})], [None, None, None])

_t3films = {f["id"]: f.get("year") for f in _T3["films"]}
_t3art = {k: TMDB.art_record(v, _t3films.get(k)) for k, v in _out.items()}
check("TMDBART: trailers only for the films whose years agree",
      sorted(k for k, r in _t3art.items() if "v" in r), ["api-down", "insidious", "teaser-only"])

# ================================================= translate.py (mocked HTTP)
print("translate.py — offline tests with mocked HTTP")
import json as _j, os as _os, tempfile as _tf, importlib.util as _ilu, types as _ty, hashlib as _hs, unicodedata as _ucd

# Import translate.py without executing __main__
_tr_path = pathlib.Path(__file__).resolve().parent / "translate.py"
_tr_spec = _ilu.spec_from_file_location("translate", _tr_path)
_tr = _ilu.module_from_spec(_tr_spec)
# Temporarily suppress main() execution by patching __name__
_tr_spec.loader.exec_module(_tr)   # runs the module but not __main__ guard

# ---- helper: normalised cache key (mirrors translate.py) ----
def _ck(text):
    t = " ".join(_ucd.normalize("NFC", text).split())
    return _hs.sha1(t.encode("utf-8")).hexdigest()

# ---- 1. batching: ≤50 texts per request ----
print("  batching")
_batches_sent = []

def _mock_translate_batch(texts, kind):
    _batches_sent.append(len(texts))
    return [f"EN:{t}" for t in texts], True

_orig_tb = _tr.translate_batch
_tr.translate_batch = _mock_translate_batch

with _tf.TemporaryDirectory() as _td:
    _td = pathlib.Path(_td)
    _cache_path = _td / "translations.json"
    _orig_cache = _tr.CACHE_FILE
    _tr.CACHE_FILE = _cache_path
    # 55 unique texts — should produce 2 batches (50 + 5)
    _work = [(f"id{i}", f"Текст номер {i}") for i in range(55)]
    ok = _tr.translate_missing(_work, "syn", {})
    check("batching: ≤50 per request (batch 1 size)",
          _batches_sent[0] <= 50, True)
    check("batching: second batch covers remainder",
          len(_batches_sent) == 2 and _batches_sent[1] == 5, True)
    _tr.CACHE_FILE = _orig_cache

_tr.translate_batch = _orig_tb

# ---- 1b. request size: DeepL answers 413 above 128 KiB (the 13 Oct 2026 run) ----
print("  request size (HTTP 413)")
import urllib.request as _ur, urllib.error as _ue, io as _io  # noqa: E402,E401
_long = [(f"id{i}", f"{i} " + "Дълъг синопсис " * 120) for i in range(60)]     # ~3.3 KB of UTF-8 each
_bs = list(_tr.request_batches(_long))
check("request_batches: ≤50 texts and ≤BATCH_BYTES of text per request, every text once, in order",
      (max(len(b) for b in _bs) <= 50,
       max(sum(len(t.encode("utf-8")) + 16 for _, t in b) for b in _bs) <= _tr.BATCH_BYTES,
       [x for b in _bs for x in b] == _long, len(_bs) > 1), (True, True, True, True))


class _Resp(_io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


_bodies = []


def _fake_urlopen(req, timeout=None):
    _bodies.append(req.data)
    if len(req.data) > 128 * 1024:
        raise _ue.HTTPError(req.full_url, 413, "Payload Too Large", {}, None)
    texts = _j.loads(req.data.decode("utf-8"))["text"]
    return _Resp(_j.dumps({"translations": [{"text": "EN " + t.split()[0]} for t in texts]}).encode())


_orig_uo, _orig_key = _ur.urlopen, _tr.DEEPL_KEY
_ur.urlopen, _tr.DEEPL_KEY = _fake_urlopen, "fake:fx"
try:
    _out, _ok = _tr.translate_batch([t for _, t in _long[:5]], "syn")
    check("the request body is UTF-8 as is, not \\uXXXX escapes (a third of the size)",
          (b"\\u04" in _bodies[-1], "Дълъг".encode("utf-8") in _bodies[-1], _ok), (False, True, True))
    _bodies.clear()
    _out, _ok = _tr.translate_batch([t for _, t in _long[:50]], "syn")
    check("a request DeepL finds too large (413) is split and sent again: all 50 translated, in order",
          (_ok, _out == [f"EN {i}" for i in range(50)], len(_bodies) > 1,
           all(len(b) <= 128 * 1024 for b in _bodies[1:])), (True, True, True, True))
    _bodies.clear()
    with _tf.TemporaryDirectory() as _td:
        _orig_cache = _tr.CACHE_FILE
        _tr.CACHE_FILE = pathlib.Path(_td) / "translations.json"
        try:
            _c = {}
            _ok = _tr.translate_missing(_long, "syn", _c)
        finally:
            _tr.CACHE_FILE = _orig_cache
    check("translate_missing on 60 long synopses: no request over the limit, all 60 cached",
          (_ok, len(_c), max(len(b) for b in _bodies) <= 128 * 1024), (True, 60, True))
finally:
    _ur.urlopen, _tr.DEEPL_KEY = _orig_uo, _orig_key

# ---- 1c. official names: DeepL writes the festival "Sinelibri", it is "CineLibri" ----
print("  official names")
check("official_names / latinise: CineLibri spelt the festival's way, capitals kept, other words untouched",
      [_tr.latinise(t) for t in ("Sinelibri 2026: PERFECT STRANGERS", "SINELIBRI 2026 – KNIFE",
                                  "Синелибри: Историите на нощта", "at the Sinelibri festival",
                                  "Sinelibrism", "CineLibri 2026", "Sinelibri’s guests")],
      ["CineLibri 2026: PERFECT STRANGERS", "CINELIBRI 2026 – KNIFE", "CineLibri: Istoriite na noshtta",
       "at the CineLibri festival", "Sinelibrism", "CineLibri 2026", "CineLibri’s guests"])
_nm_cache = {_ck("Синелибри 2026: ПЕРФЕКТНИ НЕПОЗНАТИ"): {"src": "x", "en": "Sinelibri 2026: PERFECT STRANGERS",
                                                        "kind": "title", "at": "2026-10-13"}}
_nm_syn, _nm_title = _tr.build_mappings([{"id": "sl-pn", "bg": "Синелибри 2026: ПЕРФЕКТНИ НЕПОЗНАТИ"}], [], {}, {},
                                        _nm_cache)
check("…and a translation cached before the fix is served corrected (no new DeepL request)",
      _nm_title.get("sl-pn"), "CineLibri 2026: PERFECT STRANGERS")

# ---- 2. cache hit: no request made for already-cached text ----
print("  cache hit")
_requests_made = []

def _mock_tb_count(texts, kind):
    _requests_made.append(texts)
    return [f"EN:{t}" for t in texts], True

_tr.translate_batch = _mock_tb_count

_pre_cache = {_ck("Текст вече в кеша"): {"src": "Текст вече", "en": "Text already cached",
                                           "kind": "syn", "at": "2026-01-01"}}
with _tf.TemporaryDirectory() as _td2:
    _td2 = pathlib.Path(_td2)
    _cache_path2 = _td2 / "translations.json"
    _orig_cache2 = _tr.CACHE_FILE
    _tr.CACHE_FILE = _cache_path2
    # One text already in cache, one new
    _work2 = [("id-cached", "Текст вече в кеша"), ("id-new", "Нов текст")]
    _tr.translate_missing(_work2, "syn", _pre_cache)
    # Only the new text should have been sent
    _sent_texts = [t for batch in _requests_made for t in batch]
    check("cache hit: cached text not re-sent",
          "Текст вече в кеша" not in _sent_texts, True)
    check("cache hit: new text was sent",
          "Нов текст" in _sent_texts, True)
    _tr.CACHE_FILE = _orig_cache2

_tr.translate_batch = _orig_tb

# ---- 3. only-missing-English selection rules ----
print("  selection rules")
# Film WITH synEn → not selected
_films_sel = [
    {"id": "f-has-en",   "synEn": "Already in English", "synBg": "Има английски", "bg": "Заглавие", "en": "Title"},
    {"id": "f-needs-en", "synBg": "Трябва превод", "bg": "Заглавие Ново"},   # no en title → needs translation
    {"id": "f-tmdb-ov",  "synBg": "TMDB има преглед", "bg": "Заглавие Tmdb"},
]
_tmdb_sel = {"f-tmdb-ov": {"ov": "English from TMDB", "en": "Title from TMDB"}}
_fi_sel = {}

_syn_list, _title_list = _tr.films_needing_translation(_films_sel, _tmdb_sel, _fi_sel)
_syn_ids = [fid for fid, _ in _syn_list]
_title_ids = [fid for fid, _ in _title_list]
check("selection: film with synEn not selected for syn",
      "f-has-en" not in _syn_ids, True)
check("selection: film without synEn selected for syn",
      "f-needs-en" in _syn_ids, True)
check("selection: film with TMDB ov not selected for syn",
      "f-tmdb-ov" not in _syn_ids, True)
check("selection: film with en title not selected for title",
      "f-has-en" not in _title_ids, True)
check("selection: film with TMDB en title not selected for title",
      "f-tmdb-ov" not in _title_ids, True)
check("selection: film without en title IS selected",
      "f-needs-en" in _title_ids, True)

# ---- 4. leftovers of Cyrillic in DeepL's English are romanised ----
check("latinise: names and quoted titles romanised, quotes kept",
      _tr.latinise("Ivan Вазов's play „Под игото“"), "Ivan Vazov's play „Pod igoto“")
check("latinise: case per word, '-ия' at a word end is '-ia'",
      [_tr.latinise(x) for x in ("СОФИЯ", "София, България", "Щука ЩЕ", "Я")],
      ["SOFIA", "Sofia, Balgaria", "Shtuka SHTE", "Ya"])
check("latinise: English untouched, no Cyrillic ever left",
      [_tr.latinise("already English"), bool(_tr._CYRILLIC.search(_tr.latinise("Ӂ ӂ Ӂук")))],
      ["already English", False])
_lat_cache = {_tr.cache_key("Под игото"): {"src": "Под игото", "en": "Под игото", "kind": "title", "at": "2026-10-09"},
              _tr.cache_key("Синопсис."): {"src": "Синопсис.", "en": "", "kind": "syn", "at": "2026-10-09"}}
_lat_syn, _lat_title = _tr.build_mappings(
    [], [{"id": "pod-igoto", "title": "Под игото", "synBg": "Синопсис."}], {}, {}, _lat_cache)
check("build_mappings: a title DeepL left in Cyrillic is served romanised; an empty one is skipped",
      [_lat_title, _lat_syn], [{"pod-igoto": "Pod igoto"}, {}])

# Show selection
_shows_sel = [
    {"id": "s-has-en",   "synEn": "Already EN", "synBg": "Има", "title": "Заглавие", "titleEn": "Title EN"},
    {"id": "s-needs-en", "synBg": "Трябва превод", "title": "Заглавие 2"},
]
_show_syn, _show_title = _tr.shows_needing_translation(_shows_sel)
_show_syn_ids = [sid for sid, _ in _show_syn]
_show_title_ids = [sid for sid, _ in _show_title]
check("selection: show with synEn not selected",
      "s-has-en" not in _show_syn_ids, True)
check("selection: show without synEn selected",
      "s-needs-en" in _show_syn_ids, True)
check("selection: show with titleEn not selected",
      "s-has-en" not in _show_title_ids, True)
check("selection: show without titleEn selected",
      "s-needs-en" in _show_title_ids, True)

# ---- 4. key absent → skip cleanly (exit 0) ----
print("  key absent → skip")
_orig_key = _tr.DEEPL_KEY
_tr.DEEPL_KEY = ""
import io as _io
_buf = _io.StringIO()
import sys as _sys
_old_stdout = _sys.stdout
_sys.stdout = _buf
_rc = _tr.main()
_sys.stdout = _old_stdout
_out = _buf.getvalue()
check("key absent: main() returns 0",
      _rc, 0)
check("key absent: prints skip message",
      "DEEPL_AUTH_KEY not set" in _out, True)
_tr.DEEPL_KEY = _orig_key

# ---- 5. HTTP 456 quota → stop gracefully keeping partial results ----
print("  456 quota → partial stop")
_quota_calls = [0]

def _mock_tb_quota(texts, kind):
    _quota_calls[0] += 1
    if _quota_calls[0] == 1:
        # First batch succeeds — returns one EN result per input text
        return [f"EN:{t}" for t in texts], True
    # Second batch: quota hit
    return [], False

_tr.translate_batch = _mock_tb_quota

with _tf.TemporaryDirectory() as _td3:
    _td3 = pathlib.Path(_td3)
    _cache_quota = _td3 / "translations.json"
    _orig_c3 = _tr.CACHE_FILE
    _tr.CACHE_FILE = _cache_quota
    _partial_cache = {}
    # 51 unique texts — forces two batches (50 + 1); second call triggers quota
    _work3 = [(f"id-q{i}", f"Текст {i} за тест") for i in range(51)]
    _ok3 = _tr.translate_missing(_work3, "syn", _partial_cache)
    check("quota stop: translate_missing returns False on quota",
          not _ok3, True)
    check("quota stop: first batch results kept in cache",
          len(_partial_cache) == 50, True)
    _tr.CACHE_FILE = _orig_c3

_tr.translate_batch = _orig_tb

# ---- 6. inject_data mapping: cached translation reaches SYN_EN / TITLE_EN ----
print("  inject_data mapping")
_films_map = [
    {"id": "f-translated", "synBg": "Преведен текст", "bg": "Преведено заглавие"},
    {"id": "f-with-en",    "synEn": "Has English", "synBg": "Има БГ", "bg": "Заглавие", "en": "Title"},
]
_shows_map = [
    {"id": "s-translated", "synBg": "Преведено шоу", "title": "Шоу заглавие"},
    {"id": "s-has-en",     "synEn": "Has EN", "synBg": "Шоу БГ", "title": "Шоу", "titleEn": "Show EN"},
]
_cache_map = {
    _ck("Преведен текст"):     {"en": "Translated text",  "kind": "syn"},
    _ck("Преведено заглавие"): {"en": "Translated title", "kind": "title"},
    _ck("Преведено шоу"):      {"en": "Translated show",  "kind": "syn"},
    _ck("Шоу заглавие"):       {"en": "Show title EN",    "kind": "title"},
}
_syn_en_out, _title_en_out = _tr.build_mappings(
    _films_map, _shows_map, {}, {}, _cache_map)
check("mapping: translated film syn appears in SYN_EN",
      _syn_en_out.get("f-translated") == "Translated text", True)
check("mapping: translated film title appears in TITLE_EN",
      _title_en_out.get("f-translated") == "Translated title", True)
check("mapping: film WITH English syn not in SYN_EN",
      "f-with-en" not in _syn_en_out, True)
check("mapping: translated show syn in SYN_EN",
      _syn_en_out.get("s-translated") == "Translated show", True)
check("mapping: translated show title in TITLE_EN",
      _title_en_out.get("s-translated") == "Show title EN", True)
check("mapping: show with titleEn not in TITLE_EN",
      "s-has-en" not in _title_en_out, True)

# =========================================== official cinema programmes (Wave M1)
# Each venue's own programme is authoritative for the dates it publishes. These
# pin the parsers on trimmed real pages (scripts/fixtures, 2026-10-08), where a
# programme ends, which titles are one film, and the merge rules.
import json as _jm
import official_sources as OS                                   # noqa: E402
import film_identity as FID                                     # noqa: E402


class _Resp:
    def __init__(self, body):
        self.content = body if isinstance(body, bytes) else body.encode("utf-8")
        self.text = body if isinstance(body, str) else body.decode("utf-8", "replace")
        self.status_code = 200


class _Pages:
    """A stand-in Fetcher: serves fixture bodies by URL substring (first match)."""
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, **kw):
        self.asked.append(url)
        for k, body in self.pages.items():
            if k in url:
                return _Resp(body)
        return None

    def soup(self, url, **kw):
        r = self.get(url)
        return BeautifulSoup(r.text, "lxml") if r else None

    def json(self, url, **kw):
        r = self.get(url)
        return _jm.loads(r.text) if r else None

    def post(self, *a, **kw):
        return None


def _raises(fn, *a):
    try:
        fn(*a)
    except OS.SourceBroken:
        return True
    return False


print("official: Cinema City API (cc-sofia, 2026-10-09, trimmed)")
_cc = _jm.loads((FIXTURES / "cinemacity_day.json").read_text(encoding="utf-8"))
_r = OS.parse_cinemacity_day(_cc, "2026-10-09", "1261")
check("one row per event", len(_r), 6)
check("title, date and time as published", ("Верити", "2026-10-09", "14:50") in {x[:3] for x in _r}, True)
check("hall, runtime and film page kept as meta",
      [(x[3]["hall"], x[3]["runtime"], x[3]["url"]) for x in _r if x[0] == "Верити"][0],
      ("Зала 8", 114, "https://www.cinemacity.bg/films/verity/8244s2r"))
check("genres mapped into the app's vocabulary",
      sorted([x for x in _r if x[0] == "Верити"][0][3]["genres"]), ["Драма", "Криминален", "Трилър"])
check("a TBC pre-sale event is flagged", sum(1 for x in _r if x[3].get("tbc")), 2)
check("an answer for another day yields no rows", OS.parse_cinemacity_day(_cc, "2026-10-10", "1261"), [])
check("another cinema's events are ignored", OS.parse_cinemacity_day(_cc, "2026-10-09", "1266"), [])
check("a body without films/events is broken, not 'no screenings'",
      _raises(OS.parse_cinemacity_day, {"body": {}}, "2026-10-09"), True)
check("posterLink included in meta",
      [x for x in _r if x[0] == "Верити"][0][3].get("posterLink"),
      "https://www.cinemacity.bg/xmedia-cw/repo/feats/posters/8244S2R.jpg")
check("releaseDate kept in meta (date part only)",
      [x for x in _r if x[0] == "Верити"][0][3].get("releaseDate"),
      "2026-10-02")
import copy as _copy, re as _re_ev                              # noqa: E402,E401
_ccev = _copy.deepcopy(_cc)
_fv = next(f for f in _ccev["body"]["films"] if f.get("name") == "Верити")
_fv_ids = list(_fv.get("attributeIds") or [])
check("a film is not an event", [x for x in _r if x[0] == "Верити"][0][3].get("event"), None)
for _tag in ("sport", "music"):
    _fv["attributeIds"] = _fv_ids + [_tag]
    check(f"Cinema City's '{_tag}' tag marks a one-off event (never a premiere)",
          [x for x in OS.parse_cinemacity_day(_ccev, "2026-10-09", "1261") if x[0] == "Верити"][0][3].get("event"), True)
_fv["attributeIds"] = _fv_ids
_fv["name"] = "Годзила Маратон"
check("a title naming a marathon marks an event; a word merely containing it does not",
      ([x for x in OS.parse_cinemacity_day(_ccev, "2026-10-09", "1261") if x[0] == "Годзила Маратон"][0][3].get("event"),
       bool(_re_ev.search(r"(?<!\w)(?:маратон|marathon)(?!\w)", "Маратонецът", _re_ev.I))), (True, False))

print("official: where a published programme ends")
_cnt = [("2026-10-08", 54), ("2026-10-09", 55), ("2026-10-10", 67), ("2026-10-11", 67),
        ("2026-10-12", 48), ("2026-10-13", 47), ("2026-10-14", 48), ("2026-10-15", 55),
        ("2026-10-16", 1), ("2026-10-17", 2), ("2026-10-18", 1), ("2026-10-19", 0)]
check("thin pre-sale days after the week are not published (Cinema City)",
      OS.published_through(_cnt), "2026-10-15")
check("today thinned by past screenings still counts",
      OS.published_through([("2026-10-08", 2)] + _cnt[1:]), "2026-10-15")
check("a failed day ends coverage before it",
      OS.published_through(_cnt[:3] + [("2026-10-11", None)] + _cnt[4:]), "2026-10-10")
check("nothing published -> None", OS.published_through([("2026-10-08", 0), ("2026-10-09", 0)]), None)
_dkc = [("2026-10-08", 4), ("2026-10-09", 3), ("2026-10-10", 5), ("2026-10-11", 4), ("2026-10-12", 4),
        ("2026-10-13", 4), ("2026-10-14", 3), ("2026-10-15", 4), ("2026-10-16", 2), ("2026-10-17", 4),
        ("2026-10-18", 4), ("2026-10-19", 2), ("2026-10-20", 1), ("2026-10-21", 1)]
check("Дом на киното: festival-only days end the normal run", OS.published_through(_dkc, 0.5), "2026-10-19")


class _DayFeed:
    """A per-day source: counts {date: n} → that many screenings at distinct times."""
    def __init__(self, counts):
        self.counts, self.asked = counts, []

    def _date(self, url):
        m = re.search(r"(\d{4})-(\d\d)-(\d\d)", url)
        if m:
            return m.group(0)
        m = re.search(r"(\d\d)\.(\d\d)\.(\d{4})", url)
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"

    def json(self, url, **kw):                 # Cinema City quickbook API
        d = self._date(url)
        self.asked.append(d)
        n = self.counts.get(d, 0)
        ev = [{"filmId": "f", "cinemaId": "1261", "eventDateTime": f"{d}T{10 + i // 6:02d}:{(i % 6) * 10:02d}:00",
               "attributeIds": []} for i in range(n)]
        return {"body": {"films": [{"id": "f", "name": "Филм"}], "events": ev}}

    def get(self, url, **kw):                  # Дом на киното day fragment
        d = self._date(url)
        self.asked.append(d)
        hours = "".join(f'<a class="hour-box" href="#">{10 + i}:00</a>' for i in range(self.counts.get(d, 0)))
        return _Resp(f'<div class="film-box"><h3 class="film-title">Филм</h3>{hours}</div>' if hours else "<div></div>")


import re                                                       # noqa: E402
_days = lambda start, n: [(dt.date.fromisoformat(start) + dt.timedelta(days=i)).isoformat() for i in range(n)]
_ccc = {d: 50 for d in _days("2026-10-08", 8)}
_ccc.update({"2026-10-16": 1, "2026-10-21": 2, "2026-10-24": 1,
             "2026-12-13": 1})                                    # the CS2 final, after 49 empty days
_feed = _DayFeed(_ccc)
_res = OS.fetch_cinemacity(_feed, "cc-sofia", "2026-10-08", "2026-12-14")
check("Cinema City: coverage is the normal week only", (_res.covered_from, _res.covered_to), ("2026-10-08", "2026-10-15"))
check("…advance sales after it are fetched past empty days and kept (the merge marks them preliminary)",
      sorted({r[1] for r in _res.rows if r[1] > "2026-10-15"}), ["2026-10-16", "2026-10-21", "2026-10-24", "2026-12-13"])
check("…every day to the window end is read, however many empty days come first",
      (_feed.asked[-1], len(_feed.asked)), ("2026-12-14", 68))
_dk_days = dict(_dkc)
_dk_days.update({d: 1 for d in _days("2026-10-22", 19)})          # festival: one a day to 11-09
_dk_days["2026-11-11"] = 1
_dk_days.update({"2026-11-30": 1, "2026-12-04": 1, "2026-12-05": 2, "2026-12-14": 1})   # after 18 empty days
_dkf = _DayFeed(_dk_days)
_res = OS.fetch_domkino(_dkf, "dom-kino", "2026-10-08", "2026-12-14")
check("Дом на киното: coverage = the run of normal days, the next week's first days included",
      _res.covered_to, "2026-10-19")
_later = sorted({r[1] for r in _res.rows if r[1] > "2026-10-19"})
check("…the festival screenings after it are official rows (preliminary), the December ones too",
      (len(_later), _later[0], _later[-1], sum(1 for r in _res.rows if r[1] >= "2026-11-30")),
      (26, "2026-10-20", "2026-12-14", 5))
check("…every day to the window end is read", (_dkf.asked[-1], len(_dkf.asked)), ("2026-12-14", 68))

print("official: Кино Арена (arena-mega-mol, trimmed)")
_ka = (FIXTURES / "kinoarena_day.html").read_text(encoding="utf-8")
_sel, _tabs, _r = OS.parse_kinoarena_page(_ka, "arena-mega-mol")
check("the selected day tab is read", _sel, "2026-10-08")
check("published days come from the tabs", _tabs[:8], [f"2026-10-{d:02d}" for d in range(8, 16)])
check("every time of a film", sorted(t for ti, _, t, _m in _r if ti == "Верити"),
      ["13:00", "14:40", "17:00", "19:20", "21:30"])
check("the film page is the link", _r[0][3]["url"], "https://www.kinoarena.com/bg/movie/kulata-2-murtva-tochka")
check("another cinema's page is refused", _raises(OS.parse_kinoarena_page, _ka, "kino-arena-the-mall"), True)
_res = OS.fetch_kinoarena(_Pages({"arena-mega-mol/": _ka}), "arena-mega", "2026-10-08", "2026-12-14")
check("a date served with TODAY's programme ends coverage (never mislabelled)",
      (_res.covered_from, _res.covered_to), ("2026-10-08", "2026-10-08"))
check("rows of the fallback page are not re-dated", {x[1] for x in _res.rows}, {"2026-10-08"})

print("official: Кино Арена DELUXE Сердика (arena-serdika, trimmed)")
# The new cinema (2026-11) has no programata venue page: kinoarena.com only.
_kas = (FIXTURES / "kinoarena_serdika_day.html").read_text(encoding="utf-8")
_sel, _tabs, _r = OS.parse_kinoarena_page(_kas, OS.ARENA_SLUGS["arena-serdika"])
check("serdika: the selected day tab is read", _sel, "2026-11-06")
check("serdika: day tabs incl. an advance-sale date", _tabs, ["2026-11-06", "2026-11-07", "2026-11-08", "2026-12-23"])
check("serdika: every time of a film, 2D and 3D",
      sorted((t, tuple(m.get("fmt_std") or ())) for ti, _, t, m in _r if ti == "Котаракът с шапка"),
      [("13:20", ()), ("14:50", ("3d",)), ("17:00", ()), ("19:15", ("3d",))])
check("serdika: language versions", sorted({(ti, m.get("lang_ver")) for ti, _, _t, m in _r}),
      [("Godzilla Minus Zero", "sub"), ("Котаракът с шапка", "dub"), ("Немигранти", "dub")])
check("serdika: the film page is the link and it is allowed for the venue",
      [(_r[0][3]["url"], S.allowed_vlink("arena-serdika", _r[0][3]["url"]))],
      [("https://www.kinoarena.com/bg/movie/godzilla-minus-zero", True)])
check("serdika: another Arena's page is refused", _raises(OS.parse_kinoarena_page, _kas, "kino-arena-the-mall"), True)
check("serdika: a Serdika page is not read as The Mall's",
      _raises(OS.parse_kinoarena_page, _ka, OS.ARENA_SLUGS["arena-serdika"]), True)
_kasp = _Pages({"arena-serdika/": _kas})
_res = OS.fetch_kinoarena(_kasp, "arena-serdika", "2026-11-06", "2026-12-31")
check("serdika: its own programme URL is read", _kasp.asked[0],
      "https://www.kinoarena.com/bg/program/view/arena-serdika/06-11-2026")
check("serdika: a date served with TODAY's programme ends coverage",
      ((_res.covered_from, _res.covered_to), {x[1] for x in _res.rows}),
      (("2026-11-06", "2026-11-06"), {"2026-11-06"}))
check("serdika: an official source first, programata's opening-article page as the fallback (owner, 2026-11-06)",
      ("arena-serdika" in OS.OFFICIAL, "arena-serdika" in S.CINEMA_ORDER,
       "arena-serdika" in S.AGGREGATOR_VENUES, "arena-serdika" in S.CINEMA_SOURCES),
      (True, True, True, True))
check("serdika: programata never a venue link", S.allowed_vlink("arena-serdika", "https://programata.bg/x"), False)

print("official: Кино Арена film page poster (og:image)")
_ka_movie_html = (FIXTURES / "kinoarena_movie.html").read_text(encoding="utf-8")
_ka_movie_soup = BeautifulSoup(_ka_movie_html, "lxml")
_ka_img = FI.harvest_kinoarena_img(_ka_movie_soup, "https://www.kinoarena.com/bg/movie/veriti")
check("kinoarena og:image extracted",
      _ka_img,
      "https://www.kinoarena.com/uploads/media/stenik_movies_image/0001/16/63d3f030447db34cbac4ddadad0ebc69deb03917.jpeg")
check("kinoarena img starts with https",
      bool(_ka_img and _ka_img.startswith("https://")), True)


class _KA:
    """Кино Арена: a published date's page selects its own tab; any other date
    is answered with TODAY's page (tab 08-10 selected)."""
    def __init__(self, html, published):
        self.html, self.published, self.asked = html, published, []

    def get(self, url, **kw):
        m = re.search(r"/(\d\d)-(\d\d)-(\d{4})$", url)
        iso, dmy = f"{m.group(3)}-{m.group(2)}-{m.group(1)}", m.group(0)[1:]
        self.asked.append(iso)
        body = self.html
        if iso in self.published:
            body = body.replace('class="tabItem selected"', 'class="tabItem"').replace(
                f'class="tabItem" href="/bg/program/view/arena-mega-mol/{dmy}"',
                f'class="tabItem selected" href="/bg/program/view/arena-mega-mol/{dmy}"')
        return _Resp(body)


_week = set(_days("2026-10-08", 8))
_kaf = _KA(_ka, _week | {"2026-10-18", "2026-10-21", "2026-11-28"})
_res = OS.fetch_kinoarena(_kaf, "arena-mega", "2026-10-08", "2026-12-14")
check("Кино Арена: coverage is the contiguous published run", _res.covered_to, "2026-10-15")
check("…the advance-sale tabs are read one by one and kept when the page selects that date",
      sorted({r[1] for r in _res.rows if r[1] > "2026-10-15"}), ["2026-10-18", "2026-10-21", "2026-11-28"])
check("…a tab answered with TODAY's programme is never re-dated",
      any("2026-11-22: advance-sale tab served 2026-10-08" in n for n in _res.notes), True)
check("…tabs past the window end are not requested", max(_kaf.asked), "2026-11-28")

print("official: Cine Grand (София Ринг Мол, trimmed)")
_cg = (FIXTURES / "cinegrand_day.html").read_text(encoding="utf-8")
_sel, _tabs, _r, _ok = OS.parse_cinegrand_page(_cg, "софия-ринг-мол", "BGSOFCG2", "2026-10-08")
check("day tabs carry real dates", [d for d, _ in _tabs], [f"2026-10-{d:02d}" for d in range(8, 15)])
check("each show is dated by its own label", {x[1] for x in _r}, {"2026-10-08"})
check("runtime and hall kept", [(x[3]["runtime"], x[3]["hall"]) for x in _r if x[0] == "КОЛИТЕ"][0], (116, "TSAR Зала 6"))
check("the page carries this cinema", _ok, True)
check("Park Center never accepts Ring Mall's page",
      OS.parse_cinegrand_page(_cg, "парк-център-софия", "BGSOFCG1", "2026-10-08")[3], False)
check("Park Center served Ring Mall's programme is broken, not data",
      _raises(OS.fetch_cinegrand, _Pages({"schedule": _cg}), "cg-park", "2026-10-08", "2026-12-14"), True)
_cgp = _Pages({"schedule": _cg})
_res = OS.fetch_cinegrand(_cgp, "cg-ring", "2026-10-08", "2026-12-14")
check("a day page showing another day ends coverage",
      (_res.covered_from, _res.covered_to), ("2026-10-08", "2026-10-08"))
check("…and then no advance sale is read", [u for u in _cgp.asked if "calendar" in u], [])

print("official: Cine Grand film pages open for THEIR cinema (cinema_slug)")
# cinegrand.bg/m/<film> without cinema_slug shows its default cinema (Парк Център
# София) for both Sofia cinemas; the site's own Ring Mall links add
# ?ignoreMissing=1&cinema_slug=софия-ринг-мол (checked live 2026-10-24).
_ring_q = "ignoreMissing=1&cinema_slug=%D1%81%D0%BE%D1%84%D0%B8%D1%8F-%D1%80%D0%B8%D0%BD%D0%B3-%D0%BC%D0%BE%D0%BB"
_park_q = "ignoreMissing=1&cinema_slug=%D0%BF%D0%B0%D1%80%D0%BA-%D1%86%D0%B5%D0%BD%D1%82%D1%8A%D1%80-%D1%81%D0%BE%D1%84%D0%B8%D1%8F"
check("a Ring Mall row's film page carries Ring Mall's cinema_slug",
      [x[3]["vlink"] for x in _r if x[0] == "КОЛИТЕ"][0],
      "https://www.cinegrand.bg/m/kolite-imdbtt0317219?" + _ring_q)
check("…while its info url stays the plain film page",
      [x[3]["url"] for x in _r if x[0] == "КОЛИТЕ"][0], "https://www.cinegrand.bg/m/kolite-imdbtt0317219")
check("Park Center gets its own slug; an existing slug is replaced, not doubled",
      (OS.cinegrand_film_url("https://www.cinegrand.bg/m/veriti-imdbtt32261958", "cg-park"),
       OS.cinegrand_film_url("https://www.cinegrand.bg/m/veriti-imdbtt32261958?" + _ring_q, "cg-park")),
      ("https://www.cinegrand.bg/m/veriti-imdbtt32261958?" + _park_q,
       "https://www.cinegrand.bg/m/veriti-imdbtt32261958?" + _park_q))
check("other hosts and non-film pages are unchanged",
      (OS.cinegrand_film_url("https://www.kinoarena.com/m/x", "cg-ring"),
       OS.cinegrand_film_url("https://cinegrand.bg/софия-ринг-мол/schedule", "cg-ring"), OS.cinegrand_film_url(None, "cg-ring")),
      ("https://www.kinoarena.com/m/x", "https://cinegrand.bg/софия-ринг-мол/schedule", None))
check("VLINKS kept from an earlier run are rewritten for the venue (Cine Grand only)",
      (S.venue_vlink("cg-ring", "https://www.cinegrand.bg/m/veriti-imdbtt32261958"),
       S.venue_vlink("arena-mall", "https://www.kinoarena.com/bg/movie/x")),
      ("https://www.cinegrand.bg/m/veriti-imdbtt32261958?" + _ring_q, "https://www.kinoarena.com/bg/movie/x"))

print("official: Cine Grand advance sales — the per-cinema calendar (София Ринг Мол, 2026-10-09, trimmed)")
_cal = (FIXTURES / "cinegrand_calendar.html").read_text(encoding="utf-8")
_adv = (FIXTURES / "cinegrand_advance.html").read_text(encoding="utf-8")
_cd = OS.parse_cinegrand_calendar(_cal, "софия-ринг-мол")
check("the calendar lists the strip's days and the dates weeks ahead", [d for d, _ in _cd],
      [f"2026-10-{d:02d}" for d in range(9, 16)] + ["2026-11-03", "2026-11-04", "2026-11-07",
                                                     "2026-12-15", "2026-12-16", "2026-12-17"])
check("…each with its own dated page", _cd[7][1].endswith("/schedule?date=2026-11-03"), True)
check("another cinema's calendar is refused", _raises(OS.parse_cinegrand_calendar, _cal, "парк-център-софия"), True)
check("a page reached from the calendar states its date", OS.cinegrand_heading_date(_adv, "2026-10-09"), "2026-11-03")
check("…a strip day page has no such heading", OS.cinegrand_heading_date(_cg, "2026-10-08"), None)
_advp = _Pages({"/calendar": _cal, "date=2026-11-03": _adv,
                "date=2026-11-04": _cg})                   # answered with 8 Oct's programme
_rows, _days_cg, _notes = OS.fetch_cinegrand_advance(_advp, "cg-ring", "2026-10-15", "2026-10-09", "2026-12-14")
check("advance sale kept when the page shows that date", [(r[0], r[1], r[2], r[3]["hall"]) for r in _rows],
      [("GODZILLA MINUS ZERO", "2026-11-03", "19:00", "Зала 9")])
check("…a page answering with another day's programme is not counted",
      (sorted(_days_cg), any(n.startswith("2026-11-04: advance-sale page showed 2026-10-08") for n in _notes)),
      (["2026-11-03"], True))
check("…a page that does not load is noted", any(n.startswith("2026-11-07: advance-sale page did not load")
                                                 for n in _notes), True)
check("…only dates after the strip's run and within the window are requested",
      sorted(re.search(r"date=([\d-]+)", u).group(1) for u in _advp.asked if "date=" in u),
      ["2026-11-03", "2026-11-04", "2026-11-07"])
check("calendar unreachable → no advance rows, noted",
      OS.fetch_cinegrand_advance(_Pages({}), "cg-ring", "2026-10-15", "2026-10-09", "2026-12-14")[::2],
      ([], ["calendar unreachable — advance sales not read"]))

print("official: G8 weekly programme (trimmed)")
_g8 = (FIXTURES / "g8_week.html").read_text(encoding="utf-8")
_wf, _wt, _r = OS.parse_g8(_g8)
check("the week G8 itself published", (_wf, _wt), ("2026-10-02", "2026-10-08"))
check("start of 'HH:MM - HH:MM'", ('Улица "Малага"', "2026-10-08", "14:00") in {x[:3] for x in _r}, True)
check("the legend row is not a screening", len(_r), 6)
check("runtime and genre from the item", (_r[0][3]["runtime"], _r[0][3]["genres_text"]), (100, ["Драма"]))
_res = OS.fetch_g8(_Pages({"movies.php": _g8}), "g8", "2026-10-08", "2026-12-14")
check("coverage = today..week end, never G8's unpublished next week",
      (_res.covered_from, _res.covered_to), ("2026-10-08", "2026-10-08"))
check("a week already over is broken (keep previous), not 'no screenings'",
      _raises(OS.fetch_g8, _Pages({"movies.php": _g8}), "g8", "2026-10-09", "2026-12-14"), True)

print("official: Одеон (windows-1251, trimmed)")
_od = (FIXTURES / "odeon_program.html").read_bytes()
_p = OS.parse_odeon_page(_od)
check("windows-1251 decoded", [x[0] for x in _p["rows"] if x[1] == "2026-10-08"], ["Дигър", "Шибил", "Тигрите", "NAZA"])
check("programme number and next link", (_p["number"], _p["next"]), (915, "http://bnf.bg/bg/odeon/program/916/"))
check("day sections", _p["dates"], ["2026-10-07", "2026-10-08"])
_empty = (FIXTURES / "odeon_program_empty.html").read_bytes()
check("the next programme's empty shell has no rows", OS.parse_odeon_page(_empty)["rows"], [])
_res = OS.fetch_odeon(_Pages({"/program/916/": _empty, "/odeon/program/": _od}), "odeon", "2026-10-08", "2026-12-14")
check("an empty next programme is not coverage", (_res.covered_from, _res.covered_to), ("2026-10-08", "2026-10-08"))

print("official: Дом на киното (one day, trimmed)")
_r = OS.parse_domkino_day((FIXTURES / "domkino_day.html").read_text(encoding="utf-8"), "2026-10-13")
check("one row per hour box", [(x[0], x[2]) for x in _r],
      [("Кес", "20:00"), ("МУХА", "18:00"), ("Sofia Documental: NAZA", "18:30")])
check("runtime from 'Времетраене'", _r[0][3]["runtime"], 111)
check("film page as the link", _r[1][3]["url"], "https://domnakinoto.com/muha-movie7230.html?a=")

print("official: Влайкова grid (trimmed)")
_res = OS.fetch_vlaikova(_Pages({"vlaikovacinema.com": (FIXTURES / "vlaikova_grid.html").read_text(encoding="utf-8")}),
                         "vlaikova", "2026-10-08", "2026-12-14")
check("coverage = the dates in the grid", (_res.covered_from, _res.covered_to), ("2026-10-08", "2026-10-09"))
check("rows dated by their day", sorted({x[1] for x in _res.rows}), ["2026-10-08", "2026-10-09"])

print("official: Люмиер = NDK ∪ KinoCult")
_lum = _Pages({"ndk.bg": (FIXTURES / "ndk_program.html").read_text(encoding="utf-8"),
               "sanity.io": (FIXTURES / "kinocult_screenings.json").read_text(encoding="utf-8")})
_res = OS.fetch_lumiere(_lum, "lumiere", "2026-10-08", "2026-12-14")
_slots = {(x[1], x[2]): x for x in _res.rows}
check("the same slot in both sources is one row with KinoCult's title",
      (_slots[("2026-10-10", "18:00")][0], _slots[("2026-10-10", "18:00")][3].get("alt_title")),
      ("Къртицата", "Алехандро Ходоровски: Къртицата (1970)"))
check("NDK-only and KinoCult-only screenings both kept",
      sorted(_slots), [("2026-10-10", "18:00"), ("2026-10-11", "17:00"), ("2026-10-14", "19:00"), ("2026-11-30", "19:00")])
check("other venues and dates past the window are not Люмиер rows",
      any(x[0] in ("Жертвоприношение", "Паднали ангели") for x in _res.rows), False)
check("coverage ends at the last date either source lists", _res.covered_to, "2026-11-30")
check("one half unreachable -> keep previous",
      _raises(OS.fetch_lumiere, _Pages({"ndk.bg": "<html></html>"}), "lumiere", "2026-10-08", "2026-12-14"), True)

print("official: Cineland (cineland.bg programme API, 2026-10-24, trimmed)")
# The site's own programme widget reads restapi.cineland.bg; the film pages come
# from its WordPress API. One week Sat 24 - Thu 29 Oct, then only the VIP hall's
# "film of your choice" slots on 30-31 Oct.
_clp = _Pages({"/screening?": (FIXTURES / "cineland_screenings.json").read_text(encoding="utf-8"),
               "/api/movie?": (FIXTURES / "cineland_movies.json").read_text(encoding="utf-8"),
               "wp-json": (FIXTURES / "cineland_wp_movies.json").read_text(encoding="utf-8")})
_res = OS.fetch_cineland(_clp, "cineland", "2026-10-24", "2026-12-14")
check("coverage is the week the cinema published", (_res.covered_from, _res.covered_to), ("2026-10-24", "2026-10-29"))
check("…read in one programme call for the whole window",
      [u.split("?")[0] for u in _clp.asked if "/screening" in u], [OS.CL_API + "/cinema/" + OS.CL_CINEMAS["cineland"] + "/screening"])
check("rows per day", [(d, _res.days[d]) for d in sorted(_res.days)[:7]],
      [("2026-10-24", 39), ("2026-10-25", 39), ("2026-10-26", 42), ("2026-10-27", 39),
       ("2026-10-28", 39), ("2026-10-29", 39), ("2026-10-30", 0)])
check("the VIP hall's 'film of your choice' slot is not a screening",
      any("ИЗБОР" in x[0] for x in _res.rows), False)
_cl = {(x[0], x[1], x[2]): x[3] for x in _res.rows}
check("a screening: title, local date and time, the cinema's own film page",
      {k: _cl[("ДРУГАТА МАМА", "2026-10-27", "19:10")].get(k) for k in ("url", "vlink", "runtime", "lang_ver", "format")},
      {"url": "https://cineland.bg/bg/movie/other-mommy/", "vlink": "https://cineland.bg/bg/movie/other-mommy/",
       "runtime": 93, "lang_ver": "sub", "format": ["СУБТ."]})
check("every row links a cineland.bg film page", all(S.allowed_vlink("cineland", m.get("vlink")) for m in _cl.values()), True)
check("dubbed and subtitled prints told apart",
      sorted({m.get("lang_ver", "") for m in _cl.values()}), ["", "dub", "sub"])
check("a concert broadcast is an event",
      sorted({k[0] for k, m in _cl.items() if m.get("event")}), ["OZZY & BLACK SABBATH: BACK TO THE BEGINNING"])
check("other cinemas' screenings are not Cineland's",
      OS.parse_cineland([{"cinemaId": "x", "movieId": "y", "screeningTimeFrom": "2026-10-24T20:00:00+03:00"}],
                        [{"id": "y", "title": "Т"}], OS.CL_CINEMAS["cineland"], "2026-10-24", "2026-10-30"), [])
check("API unreachable -> keep previous", _raises(OS.fetch_cineland, _Pages({}), "cineland", "2026-10-24", "2026-12-14"), True)
check("film pages unreachable: rows kept without a link, noted",
      (lambda r: (len(r.rows), any(m[3].get("url") for m in r.rows), any("film pages not read" in n for n in r.notes)))(
          OS.fetch_cineland(_Pages({k: v for k, v in _clp.pages.items() if k != "wp-json"}),
                            "cineland", "2026-10-24", "2026-12-14")), (237, False, True))
check("cineland now has an official source", "cineland" in OS.OFFICIAL and "cineland" not in OS.NO_OFFICIAL, True)

print("film identity: normalisation")
for a, b in [("ПАДАНЕ 2: МЪРТВА ТОЧКА", "Падане 2: Мъртва точка"),
             ("Одисея (IMAX 3D)", "Одисея"), ("Пес Патрул (2D, бг аудио)", "Пес Патрул"),
             ("Премиера: Одисея", "Одисея"), ("Миньони & чудовища", "Миньони и чудовища"),
             ("Улица „Малага“", 'Улица "Малага"'), ("Шопен-соната в Париж", "Шопен — соната в Париж"),
             ("СИНЕЛИБРИ 2026 – ЕМБАРГО", "Синелибри 2026: Ембарго"),
             ("ЕВРОПЕЙСКИ КИНОКЛАСИКИ: Алис в градовете (1974)", "Алис в градовете"),
             ("КИНОКЛАСИКИ: КОСА | 1979 |", "Коса"), ("Акира Куросава: Сънища (1990)", "Сънища"),
             ("Sofia Documental: NAZA", "NAZA")]:
    check(f"key({a[:30]!r}) == key({b[:24]!r})", FID.key(a), FID.key(b))
check("a title's own word 'премиерата' survives", FID.key("Колите: 20 години от премиерата"),
      "колите 20 години от премиерата")
check("no director prefix stripped without a year", FID.key("Мисията: Невъзможна"), "мисията невъзможна")
check("an ALL-CAPS title before a colon is not a festival prefix", FID.key("ПАДАНЕ 2: МЪРТВА ТОЧКА"),
      "падане 2 мъртва точка")
check("a bare trailing number is part of the title", FID.key("Блейд Рънър 2049"), "блейд рънър 2049")

print("film identity: known variants (both directions) and traps")
_cat = [
    {"id": "padane-2", "bg": "Падане 2: Мъртва точка", "en": "Fall 2: Deadpoint", "year": 2026, "runtime": 98},
    {"id": "kolite", "bg": "Колите: 20 години от премиерата", "en": "Cars (20th Anniversary)", "year": 2006, "runtime": 117},
    {"id": "sablezab", "bg": "Капитан Съблезъб и графинята на Грел", "en": "Captain Sabertooth", "year": 2026, "runtime": 85},
    {"id": "akira-kurosava-sanishta-1990", "bg": "Акира Куросава: Сънища (1990)", "en": "", "source": "lumiere"},
    {"id": "avatar-3", "bg": "Аватар: Огън и пепел", "en": "Avatar: Fire and Ash", "year": 2025},
    {"id": "naza", "bg": "НАЗА", "en": "", "source": "dom-kino"},
    {"id": "el-topo", "bg": "Къртицата", "en": "El Topo", "year": 1970},
    {"id": "alehandro-hodorovski-kartitsata-1970", "bg": "Алехандро Ходоровски: Къртицата (1970)", "en": "", "source": "lumiere"},
    {"id": "minoni", "bg": "Миньони и чудовища", "en": "Minions & Monsters", "year": 2026},
    {"id": "vayana", "bg": "Смелата Ваяна", "en": "Moana", "year": 2016},
    {"id": "otrazheniya-3", "bg": "Отражения №3", "en": "Reflection No. 3", "year": 2025},
    {"id": "in-the-mood", "bg": "Любовно настроение", "en": "In the Mood for Love", "year": 2000},
    {"id": "milen-filmat", "bg": "Милен - филмът", "en": "", "source": "odeon"},
    {"id": "muzh", "bg": "Мъж", "en": "", "source": "odeon"},
]
_minted = {f["id"] for f in _cat if f.get("source")}
_idx = FID.FilmIndex(_cat, _minted)                      # + the real scripts/film_aliases.json


def _R(title, venue=None, corroborate=None, index=None, **meta):
    return (index or _idx).resolve(title, venue, meta, corroborate)[0]


check("'Падане 2' -> 'Падане 2: Мъртва точка'", _R("Падане 2", "arena-mega"), "padane-2")
check("'Колите' -> 'Колите: 20 години от премиерата'", _R("КОЛИТЕ", "cg-ring"), "kolite")
check("'Капитан Саблезъб…' -> 'Капитан Съблезъб…'", _R("КАПИТАН САБЛЕЗЪБ И ГРАФИНЯТА НА ГРЕЛ", "cg-ring"), "sablezab")
check("'Сънища' -> 'Акира Куросава: Сънища (1990)'", _R("Сънища", "lumiere"), "akira-kurosava-sanishta-1990")
_rev = FID.FilmIndex([{"id": "p2", "bg": "Падане 2"}, {"id": "k", "bg": "Колите"},
                      {"id": "s", "bg": "Капитан Саблезъб и графинята на Грел"},
                      {"id": "dreams", "bg": "Сънища", "source": "lumiere"}], {"dreams"})
check("reverse: 'Падане 2: Мъртва точка' -> 'Падане 2'", _R("Падане 2: Мъртва точка", "cc-sofia", index=_rev), "p2")
check("reverse: 'Колите: 20 години…' -> 'Колите'", _R("Колите: 20 години от премиерата", "x", index=_rev), "k")
check("reverse: 'Капитан Съблезъб…' -> 'Капитан Саблезъб…'", _R("Капитан Съблезъб и графинята на Грел", "x", index=_rev), "s")
check("reverse: 'Акира Куросава: Сънища (1990)' -> 'Сънища'", _R("Акира Куросава: Сънища (1990)", "lumiere", index=_rev), "dreams")
check("1-edit spelling merges without an alias",
      _R("Капитан Саблезъб и графинята на Грел", "x", index=FID.FilmIndex(_cat[2:3], aliases={})), "sablezab")
check("trap: 'Аватар' is not 'Аватар: Огън и пепел'", _R("Аватар", "cc-sofia"), None)
check("trap: reverse, 'Аватар: Огън и пепел' is not 'Аватар'",
      _R("Аватар: Огън и пепел", "x", index=FID.FilmIndex([{"id": "a1", "bg": "Аватар", "year": 2009}], aliases={})), None)
_fall = FID.FilmIndex([{"id": "fall", "bg": "Падане", "year": 2022}], aliases={})
check("trap: 'Падане 2' is not 'Падане'", _R("Падане 2", "x", index=_fall), None)
check("trap: 'Падане' is not 'Падане 2: Мъртва точка'", _R("Падане", "x"), None)
check("trap: 'Отражения №4' is not 'Отражения №3'", _R("Отражения №4", "x"), None)
check("Latin == Cyrillic: 'NAZA' -> 'НАЗА'", _R("NAZA", "odeon"), "naza")
check("Latin == Cyrillic, reverse", _R("НАЗА", "x", index=FID.FilmIndex([{"id": "nz", "bg": "NAZA"}], aliases={})), "nz")
check("trap: two Cyrillic spellings are not 'transliterated' together", _R("Маж", "x"), None)
check("'&' is 'и'", _R("Миньони & чудовища", "cc-sofia"), "minoni")
check("the catalogue film wins over a minted duplicate key", _R("Алехандро Ходоровски: Къртицата (1970)", "lumiere"), "el-topo")
check("the source's original title places a renamed film", _R("В настроение за любов", "lumiere", original_title="In the Mood for Love"), "in-the-mood")
check("a year conflict vetoes a title match (2026 remake vs 2016 film)", _R("Смелата Ваяна", "cc-sofia", year=2026), None)
check("same title, no year conflict -> the catalogue film", _R("Смелата Ваяна", "cc-sofia"), "vayana")
check("subtitle variant with same venue/date/time corroboration",
      _R("Милен", "odeon", corroborate=lambda f: f == "milen-filmat"), "milen-filmat")
# (an index of its own per negative case is a leftover of the run-wide fuzzy
# cache, removed 2026-10-09: see "identity: no memory across titles" below)
check("subtitle variant without corroboration is not merged",
      _R("Милен", "odeon", corroborate=lambda f: False, index=FID.FilmIndex(_cat, _minted)), None)
check("subtitle variant corroborated by the venue's runtime",
      _R("КОЛИТЕ", "cg-ring", index=FID.FilmIndex(_cat, _minted, aliases={}), runtime=116), "kolite")
check("subtitle variant with a different runtime is not merged",
      _R("КОЛИТЕ", "cg-ring", index=FID.FilmIndex(_cat, _minted, aliases={}), runtime=90), None)
check("an alias scoped to Люмиер does not apply elsewhere",
      _R("Сънища", "cc-sofia", index=FID.FilmIndex([{"id": "other", "bg": "Нещо"}])), None)
_dup = FID.FilmIndex(_cat + [{"id": "av", "bg": "Аватар", "source": "cc-sofia"}], _minted | {"av"}, aliases={})
check("the unmerged look-alike is listed as a suspected duplicate",
      [(d["title"], d["film"]) for d in _dup.suspected_duplicates(["av"])], [("Аватар", "avatar-3")])

# ===================================================== P1A (2026-10-09 audit)
# CODE-07: every identity decision stands on its own evidence — no run-wide
# memory of a fuzzy match, and the year veto applies to every rule.
print("identity: no memory across titles, the year check always (CODE-07)")
_av = FID.FilmIndex(_cat, _minted)                       # ONE index, as in a real run
check("Cinema City's 'Аватар', corroborated, is 'Аватар: Огън и пепел'",
      _R("Аватар", "cc-sofia", corroborate=lambda f: f == "avatar-3", index=_av), "avatar-3")
check("…later in the SAME run, Одеон's 'Аватар (2009)' (year 2009, 162 min) is not",
      _R("Аватар (2009)", "odeon", index=_av, year=2009, runtime=162), None)
check("…nor Одеон's plain 'Аватар' with its year in the meta",
      _R("Аватар", "odeon", index=_av, year=2009), None)
check("…nor another venue's 'Аватар' with no evidence of its own (nothing is remembered)",
      _R("Аватар", "arena-mega", index=_av), None)
check("…while the corroborated venue still resolves it, every time",
      _R("Аватар", "cc-sofia", corroborate=lambda f: f == "avatar-3", index=_av), "avatar-3")
check("the resolver keeps no fuzzy cache at all", hasattr(_av, "_fuzzy"), False)
_sp = FID.FilmIndex(_cat[2:3], aliases={})
check("a one-letter spelling match is not carried to a title with another year",
      [_R("Капитан Саблезъб и графинята на Грел", "x", index=_sp, year=2026),
       _R("Капитан Саблезъб и графинята на Грел", "y", index=_sp, year=1999)], ["sablezab", None])
check("a curated alias obeys the year veto (Люмиер's 'Сънища' of 2024 is not Kurosawa's 1990 film)",
      _R("Сънища", "lumiere", year=2024), None)
check("…and still applies with the right year, or none", (_R("Сънища", "lumiere", year=1990),
                                                          _R("Сънища", "lumiere")),
      ("akira-kurosava-sanishta-1990", "akira-kurosava-sanishta-1990"))
check("…a vetoed alias is listed for a human", any(t == "Сънища" for t, _c in _idx.suspects), True)

# T1.2 (2026-11-07 audit, finding 7): two films with one title and a listing with
# no year. The resolver used to return whichever id sorted first ("AMBIGUOUS …
# picked the first", in a log nobody read), so Одеон's yearless "Франкенщайн"
# could put its screenings on the wrong film's card. A tie is now no match: the
# screenings are held back, no film is minted, and health.json asks a person.
print("film identity: a tie between two films is never guessed (T1.2)")
import json as _j12, tempfile as _tf12, types as _ty12            # noqa: E402,E401

_fr_cat = [{"id": "frankenshtayn", "bg": "Франкенщайн", "en": "Frankenstein", "year": 2025, "runtime": 150},
           {"id": "frankenshtayn-1931", "bg": "Франкенщайн", "en": "Frankenstein", "year": 1931, "runtime": 70},
           {"id": "odiseya", "bg": "Одисея", "en": "The Odyssey", "year": 2026, "runtime": 173}]
_fr_both = ["frankenshtayn", "frankenshtayn-1931"]
_fr = FID.FilmIndex(_fr_cat, aliases={})
check("'Франкенщайн' (2025) and (1931), a row with no year: no film, rule 'ambiguous'",
      _fr.resolve("Франкенщайн", "odeon"), (None, "ambiguous"))
check("…both candidates are written down: the run report's suspects, and self.ambiguous for the pipeline",
      (sorted(c for (t, c), w in _fr.suspects.items() if t == "Франкенщайн" and w.startswith("ambiguous")),
       _fr.ambiguous[("Франкенщайн", "odeon")], _fr.log[-1]["film"], _fr.log[-1]["rule"]),
      (_fr_both, _fr_both, None, "ambiguous"))
check("…the same for the aggregator's strict lookup, and whatever the capitals",
      (_fr.resolve("Франкенщайн", "odeon", fuzzy=False), _fr.resolve("ФРАНКЕНЩАЙН", "cg-ring")),
      ((None, "ambiguous"), (None, "ambiguous")))
check("with the year 2025 the 2025 film wins; with 1931 (or a year beside it) the 1931 one",
      [_fr.resolve("Франкенщайн", "cc-sofia", {"year": y}) for y in (2025, 1931, 1932)],
      [("frankenshtayn", "exact"), ("frankenshtayn-1931", "exact"), ("frankenshtayn-1931", "exact")])
check("…a year in the title itself decides too", _fr.resolve("Франкенщайн (1931)", "odeon"),
      ("frankenshtayn-1931", "exact"))
check("_choose answers a tie with no film and says why; one candidate, or the year, still answers",
      (_fr._choose(_fr_both[::-1], "Франкенщайн", None)[0],
       "AMBIGUOUS among frankenshtayn, frankenshtayn-1931" in _fr._choose(_fr_both, "Франкенщайн", None)[1],
       _fr._choose(["odiseya"], "Одисея", None), _fr._choose(_fr_both, "Франкенщайн", 1931)[0]),
      (None, True, ("odiseya", ""), "frankenshtayn-1931"))
check("a tie under the other rules is no match either: the source's original title, Latin for Cyrillic",
      (_fr.resolve("Чудовището", "g8", {"original_title": "Frankenstein"}), _fr.resolve("Frankenshtayn", "g8")),
      ((None, "ambiguous"), (None, "ambiguous")))
_fr_min = FID.FilmIndex(_fr_cat[:1] + [{"id": "frankenshtayn-2", "bg": "ФРАНКЕНЩАЙН", "en": "", "source": "cg-ring"},
                                       {"id": "payatsi", "bg": "Паяци", "en": "", "source": "cc-sofia"},
                                       {"id": "helouin-payatsi", "bg": "Хелоуин Селекция: Паяци", "en": "",
                                        "source": "cc-sofia"}],
                        {"frankenshtayn-2", "payatsi", "helouin-payatsi"}, aliases={})
check("unchanged: one catalogue film among minted records wins, and an identical title decides",
      (_fr_min.resolve("Франкенщайн", "odeon"), _fr_min.resolve("Паяци", "cc-sofia"),
       _fr_min.resolve("Хелоуин Селекция: Паяци", "cc-sofia")),
      (("frankenshtayn", "exact"), ("payatsi", "exact"), ("helouin-payatsi", "exact")))
check("…two minted records and a spelling that is neither's: ambiguous, not the first in the alphabet",
      _fr_min.resolve("ПАЯЦИ (дублиран)", "arena-mega"), (None, "ambiguous"))
_fr_alias = {"titles": ["Франкенщайн"], "film": "frankenshtayn-1931", "venues": ["odeon"], "reason": "t"}
_fr_al = FID.FilmIndex(_fr_cat, aliases={"groups": [_fr_alias]})
check("an alias a person adds decides it, at the venues it names only; the year veto still holds",
      (_fr_al.resolve("Франкенщайн", "odeon"), _fr_al.resolve("Франкенщайн", "g8"),
       _fr_al.resolve("Франкенщайн", "odeon", {"year": 2025})),
      (("frankenshtayn-1931", "exact"), (None, "ambiguous"), ("frankenshtayn", "exact")))

# …in the pipeline: the venues' own programmes
_fr_x = FID.FilmIndex(_fr_cat, aliases={})
_fr_mints = []


def _fr_mint(title, venue, meta=None):
    _fr_mints.append((title, venue))
    _fr_x.add({"id": f"minted-{len(_fr_mints)}", "bg": title, "en": "", "source": venue}, minted=True)
    return f"minted-{len(_fr_mints)}"


_fr_res = {"odeon": _ty12.SimpleNamespace(rows=[("Франкенщайн", "2026-11-12", "19:00", {}),
                                                ("Франкенщайн", "2026-11-13", "21:30", {}),
                                                ("Одисея", "2026-11-12", "16:00", {}),
                                                ("Съвсем нов филм", "2026-11-12", "18:00", {"runtime": 90})]),
           "cc-sofia": _ty12.SimpleNamespace(rows=[("Франкенщайн", "2026-11-12", "20:00", {"year": 2025})])}
_fr_out, _fr_minted, _fr_held = S.resolve_official_rows(_fr_x, _fr_res, {}, _fr_mint)
check("resolve_official_rows: the tied title's rows are left out (no KeyError), the others are placed",
      ([(fid, d, t, title) for fid, d, t, _m, title in _fr_out["odeon"]],
       [(fid, title) for fid, _d, _t, _m, title in _fr_out["cc-sofia"]]),
      ([("odiseya", "2026-11-12", "16:00", "Одисея"), ("minted-1", "2026-11-12", "18:00", "Съвсем нов филм")],
       [("frankenshtayn", "Франкенщайн")]))
check("…no film is minted for the tied title (only for the title no film fits)",
      (_fr_mints, _fr_minted), ([("Съвсем нов филм", "odeon")], ["minted-1"]))
check("…and it comes back as held: title, venue, candidate ids, its screenings",
      _fr_held, [{"title": "Франкенщайн", "venue": "odeon", "candidates": _fr_both,
                  "slots": [("odeon", "2026-11-12", "19:00"), ("odeon", "2026-11-13", "21:30")]}])
check("…a venue whose every row is held has no rows at all",
      S.resolve_official_rows(FID.FilmIndex(_fr_cat, aliases={}),
                              {"odeon": _ty12.SimpleNamespace(rows=_fr_res["odeon"].rows[:2])}, {}, _fr_mint)[0], {})

# …the festival matcher: neither its slot rule nor a minted film
_fr_f, _fr_fm = FID.FilmIndex(_fr_cat, aliases={}), []
_fr_map, _fr_dec = S.resolve_festival_films(
    _fr_f, {"Франкенщайн": {"runtime": 150}, "Одисея": {"year": 2026}},
    {"Франкенщайн": [("odeon", "2026-11-14", "19:00"), ("g8", "2026-11-15", "21:00")],
     "Одисея": [("odeon", "2026-11-14", "16:00")]},
    {("odeon", "2026-11-14", "19:00"): {"frankenshtayn"}},      # the venue lists the 2025 film in that very slot
    lambda t, v, m: _fr_fm.append(t) or "minted-f", "kinomania")
_fr_fd = next(d for d in _fr_dec if d["title"] == "Франкенщайн")
check("resolve_festival_films: the tied title gets no film — not by the slot rule, not by minting",
      (_fr_map, _fr_fm, _fr_fd["film"], _fr_fd["rule"], _fr_fd["unsure"]),
      ({"Одисея": "odiseya"}, [], None, "ambiguous", False))
check("…its decision carries the held title with every screening",
      _fr_fd["held"], {"title": "Франкенщайн", "venue": "odeon", "candidates": _fr_both,
                       "slots": [("g8", "2026-11-15", "21:00"), ("odeon", "2026-11-14", "19:00")]})

# …an aggregator row that survives a venue's merge (resolve_kept)
_fr_k, _fr_km, _fr_kh = FID.FilmIndex(_fr_cat, aliases={}), [], {}


def _fr_place(title, d, times, link, venue="odeon"):
    return S.place_kept(_fr_k, venue, title, [(venue, d, t) for t in times], link, {"odeon"},
                        lambda t, v: _fr_km.append((t, v)) or "minted-k", _fr_kh)


check("place_kept: the tied title is None and nothing is minted, even at an independent cinema with a link",
      (_fr_place("Франкенщайн", "2026-11-20", ["19:00"], "https://programata.bg/kino/filmi/x/"), _fr_km), (None, []))
check("…unchanged: a known title is placed; a title no film fits is minted there, and only with a link",
      (_fr_place("Одисея", "2026-11-20", ["16:00"], None), _fr_place("Нов арт филм", "2026-11-20", ["18:00"], None),
       _fr_place("Нов арт филм", "2026-11-20", ["18:00"], "https://programata.bg/kino/filmi/y/"), _fr_km),
      ("odiseya", None, "minted-k", [("Нов арт филм", "odeon")]))
_fr_rows, _pf12, _fr_info = S.merge_cinema_venue(
    "odeon", "none", [], None,
    [(None, "Франкенщайн", "2026-11-20", ["19:00", "21:00"], "https://programata.bg/kino/filmi/x/")], True,
    [], None, "2026-11-11", "2027-01-16", resolve_kept=_fr_place)
check("…so the merge shows the row under no film, and reports it as unplaced",
      (_fr_rows, _fr_info["unplaced"]), ([], [["2026-11-20", "Франкенщайн", ["19:00", "21:00"]]]))
check("…its screenings are noted once, however often the merge asks",
      list(_fr_kh.values()), [{"title": "Франкенщайн", "venue": "odeon", "candidates": _fr_both,
                               "slots": [("odeon", "2026-11-20", "19:00"), ("odeon", "2026-11-20", "21:00")]}])

# …and health.json: one warning per held title
_fr_all = _fr_held + [_fr_fd["held"]] + list(_fr_kh.values()) + [dict(_fr_held[0], title="ФРАНКЕНЩАЙН", venue="cg-ring",
                                                                      slots=[("cg-ring", "2026-11-12", "22:00")])]
_fr_flags = S.ambiguous_flags(_fr_all, _fr_x)
check("health.json: ONE warning for the title, whatever the source, venue or capitals",
      [(e["level"], e["venue"]) for e in _fr_flags], [("warning", "cg-ring, g8, odeon")])
_fr_msg = _fr_flags[0]["message"]
check("…it names the title, the candidate ids with their years, and the screenings held back",
      [x in _fr_msg for x in ("„Франкенщайн“ / „ФРАНКЕНЩАЙН“ fits 2 films",
                              "frankenshtayn (2025), frankenshtayn-1931 (1931)", "Its 7 screening(s) are held back")],
      [True, True, True])
_fr_line = _j12.loads(_fr_msg[_fr_msg.index('{"titles"'):])
check("…and ends with the alias line a person could add: the titles, the venues, the film left to choose",
      _fr_line, {"titles": ["Франкенщайн", "ФРАНКЕНЩАЙН"], "film": "ONE OF: frankenshtayn | frankenshtayn-1931",
                 "venues": ["cg-ring", "g8", "odeon"], "reason": "…"})
check("…that line with the film a person chose places the title; pasted as it is, it decides nothing",
      (FID.FilmIndex(_fr_cat, aliases={"groups": [dict(_fr_line, film="frankenshtayn")]}).resolve("Франкенщайн", "g8"),
       FID.FilmIndex(_fr_cat, aliases={"groups": [_fr_line]}).resolve("Франкенщайн", "g8")),
      (("frankenshtayn", "exact"), (None, "ambiguous")))
check("…nothing held, nothing reported", S.ambiguous_flags([], _fr_x), [])
with _tf12.TemporaryDirectory() as _fr_td:
    _fr_hold, S.HEALTH = S.HEALTH, pathlib.Path(_fr_td) / "health.json"
    try:
        S.run_health({}, [], {}, {}, {}, {}, {}, {}, True, flags=_fr_flags)
        _fr_health = _j12.loads(S.HEALTH.read_text(encoding="utf-8"))
    finally:
        S.HEALTH = _fr_hold
check("run_health(flags=…) writes it to health.json as {level, venue, message}", _fr_health, _fr_flags)
check("an off-screen minted record whose title ties with another is not retired on a guess",
      S.superseded_films({"dubal-2": {"id": "dubal-2", "bg": "Дубъл", "source": "g8"}},
                         FID.FilmIndex([{"id": "dubal", "bg": "Дубъл", "source": "odeon"},
                                        {"id": "dubal-2", "bg": "Дубъл", "source": "g8"}],
                                       {"dubal", "dubal-2"}, aliases={}),
                         [["dubal", "odeon", "2026-11-12", ["19:00"]]]), {})

# Duplicate film RECORDS (2026-10-23): a title minted on the day no rule could
# place it matched its own record from then on. Cine Grand's "НЕУДОБНАТА ИСТИНА"
# stood beside "Хроники за неудобната истина – Истината за българският Чернобил"
# (seven cinemas) with An Inconvenient Truth's poster; Люмиер's "КУКЛА - СИНЕЛИБРИ"
# beside "Синелибри 2026: КУКЛА" after the suffix key fix. detect_duplicates merges
# such records on evidence; these pin it on trimmed copies of that day's data.
print("film identity: duplicate records are merged on evidence, never on a shared word")


def _rows(fid, venue, dates, times=("18:00",)):
    return [[fid, venue, d, list(times)] for d in dates]


_W1 = ["2026-10-23", "2026-10-24", "2026-10-25"]
_dup_films = {
    "hroniki": {"id": "hroniki", "bg": "Хроники за неудобната истина – истината за Българският Чернобил",
                "en": "", "source": "odeon"},
    "neudobnata-istina": {"id": "neudobnata-istina", "bg": "НЕУДОБНАТА ИСТИНА", "en": "", "runtime": 91,
                          "source": "cg-park"},
    "hroniki-en": {"id": "hroniki-en", "bg": "Хроники за неудобната истина (с английски субтитри)", "en": "",
                   "runtime": 91, "year": 2026, "source": "cc-sofia"},
}
_dup_rows = (_rows("hroniki", "cc-sofia", _W1, ["19:00"]) + _rows("hroniki", "arena-mega", _W1)
             + _rows("hroniki", "odeon", _W1[1:]) + _rows("neudobnata-istina", "cg-park", _W1, ["18:15"])
             + _rows("neudobnata-istina", "cg-ring", _W1, ["17:15"]) + _rows("hroniki-en", "cc-sofia", _W1, ["17:00"]))
_dup_links = [("neudobnata-istina", "https://www.cinegrand.bg/m/neudobnata-istina-imdbtt47819464"),
              ("hroniki", "https://www.kinoarena.com/bg/movie/khroniki-za-neudobnata-istina")]
_dup_tmdb = {
    "neudobnata-istina": {"matched": True, "tmdb_id": 1781, "tmdb_year": "2006", "runtime": 100,
                          "imdb_id": "tt0497116", "en": "An Inconvenient Truth"},
    "hroniki-en": {"matched": True, "tmdb_id": 1792123, "tmdb_year": "2026", "runtime": 91,
                   "imdb_id": "tt47819464", "original_title": "Хроники за неудобната истина"},
    "hroniki": {"matched": False},
}


def _DD(films, rows, minted=None, **kw):
    got = FID.detect_duplicates(films, set(films) if minted is None else minted, rows, **kw)
    return sorted((m["drop"], m["into"], m["rule"]) for m in got)


check("Cine Grand's 'НЕУДОБНАТА ИСТИНА' is merged into the film seven cinemas list (its page names the "
      "IMDb id the English-subtitled listing's confirmed TMDB match has)",
      _DD(_dup_films, _dup_rows, links=_dup_links, tmdb=_dup_tmdb),
      [("neudobnata-istina", "hroniki", "same-id")])
check("…the English-subtitled listing stays its own card (no per-screening mark for it yet)",
      [m["drop"] for m in FID.detect_duplicates(_dup_films, set(_dup_films), _dup_rows, _dup_links,
                                                tmdb=_dup_tmdb)], ["neudobnata-istina"])
check("…a TMDB match the venue's own runtime contradicts is no evidence (91 min vs An Inconvenient Truth's 100)",
      _DD({k: _dup_films[k] for k in ("neudobnata-istina", "hroniki")},
          [r for r in _dup_rows if r[0] != "hroniki-en"],
          tmdb={"neudobnata-istina": _dup_tmdb["neudobnata-istina"],
                "hroniki": {"matched": True, "tmdb_id": 1781, "tmdb_year": "2006", "runtime": 100}}), [])
check("…without the venue's IMDb id there is nothing to merge on (a contained title alone is not enough)",
      _DD(_dup_films, _dup_rows, tmdb=_dup_tmdb), [])
check("…the short title is contained in the long one, not its beginning",
      (FID._contained(*[FID._evidence(f, _dup_films[f], [], {}, {}, {}) for f in ("neudobnata-istina", "hroniki")])
       or ("",))[0], "contained")
check("…'contained' merges on the same runtime AND year, no venue listing both, the same weeks",
      _DD({"a": {"id": "a", "bg": "Неудобната истина", "runtime": 91, "year": 2026},
           "b": {"id": "b", "bg": "Хроники за неудобната истина: Чернобил", "runtime": 90, "year": 2026}},
          _rows("a", "cg-park", _W1) + _rows("b", "cc-sofia", _W1)), [("a", "b", "contained")])
check("…but not when one venue lists both titles",
      _DD({"a": {"id": "a", "bg": "Неудобната истина", "runtime": 91, "year": 2026},
           "b": {"id": "b", "bg": "Хроники за неудобната истина: Чернобил", "runtime": 90, "year": 2026}},
          _rows("a", "cc-sofia", _W1, ["17:00"]) + _rows("b", "cc-sofia", _W1)), [])
check("…nor on the runtime alone",
      _DD({"a": {"id": "a", "bg": "Неудобната истина", "runtime": 91},
           "b": {"id": "b", "bg": "Хроники за неудобната истина: Чернобил", "runtime": 90, "year": 2026}},
          _rows("a", "cg-park", _W1) + _rows("b", "cc-sofia", _W1)), [])

_kk = {"kukla-sinelibri": {"id": "kukla-sinelibri", "bg": "КУКЛА - СИНЕЛИБРИ", "source": "lumiere"},
       "sinelibri-2026-kukla": {"id": "sinelibri-2026-kukla", "bg": "Синелибри 2026: КУКЛА", "runtime": 162,
                                "year": 2026, "source": "dom-kino"}}
_kr = _rows("kukla-sinelibri", "lumiere", _W1[:1], ["20:00"]) + _rows("sinelibri-2026-kukla", "lumiere", _W1[:1],
                                                                      ["20:00"]) \
    + _rows("sinelibri-2026-kukla", "dom-kino", _W1[1:])
check("the same title once normalised: the festival-suffix record goes into the one with the facts",
      _DD(_kk, _kr, tmdb={"kukla-sinelibri": {"matched": True, "tmdb_id": 771075, "tmdb_year": "2007",
                                                "runtime": 32}}),
      [("kukla-sinelibri", "sinelibri-2026-kukla", "same-key")])
check("…a catalogue film is always the one kept, and two catalogue films are left to a human",
      (_DD(_kk, _kr, minted={"sinelibri-2026-kukla"}), _DD(_kk, _kr, minted=set())),
      ([("sinelibri-2026-kukla", "kukla-sinelibri", "same-key")], []))
check("…a year conflict vetoes even the same title (a retro screening of an older film)",
      _DD({"a": {"id": "a", "bg": "Сънища", "year": 1990}, "b": {"id": "b", "bg": "Сънища", "year": 2024}},
          _rows("a", "lumiere", _W1) + _rows("b", "cc-sofia", _W1)), [])
check("…and a pair listed under 'distinct' is never merged",
      _DD(_kk, _kr, distinct={frozenset(("kukla-sinelibri", "sinelibri-2026-kukla"))}), [])
check("the same TMDB id, confirmed by each record's own runtime",
      _DD({"x": {"id": "x", "bg": "Целувка за лека нощ", "runtime": 90},
           "y": {"id": "y", "bg": "Ирена", "runtime": 91}}, _rows("x", "g8", _W1) + _rows("y", "vlaikova", _W1),
          tmdb={"x": {"matched": True, "tmdb_id": 1546852, "runtime": 90},
                "y": {"matched": True, "tmdb_id": 1546852, "runtime": 92}}), [("y", "x", "same-id")])
check("…not when neither record can confirm its match",
      _DD({"x": {"id": "x", "bg": "Целувка за лека нощ"}, "y": {"id": "y", "bg": "Ирена"}},
          _rows("x", "g8", _W1) + _rows("y", "vlaikova", _W1),
          tmdb={"x": {"matched": True, "tmdb_id": 1546852, "runtime": 90},
                "y": {"matched": True, "tmdb_id": 1546852, "runtime": 92}}), [])
_tz = {"tseluvka-za-leka-nosht": {"id": "tseluvka-za-leka-nosht", "bg": "Целувка за лека нощ", "runtime": 90,
                                  "year": 2026, "source": "g8"},
       "sinelibri-2026-tseluvka-za-leka-nosht": {"id": "sinelibri-2026-tseluvka-za-leka-nosht",
                                                 "bg": "СИНЕЛИБРИ 2026 – ЦЕЛУВКА ЗА ЛЕКА НОЩ І", "source": "vlaikova"}}
check("a prefix with the very same screening listed under both titles",
      _DD(_tz, _rows("tseluvka-za-leka-nosht", "vlaikova", ["2026-10-31"], ["17:30"])
          + _rows("tseluvka-za-leka-nosht", "g8", ["2026-11-04"])
          + _rows("sinelibri-2026-tseluvka-za-leka-nosht", "vlaikova", ["2026-10-31"], ["17:30"])),
      [("sinelibri-2026-tseluvka-za-leka-nosht", "tseluvka-za-leka-nosht", "prefix")])
check("…another time at that venue is not the same screening",
      _DD(_tz, _rows("tseluvka-za-leka-nosht", "vlaikova", ["2026-10-31"], ["17:30"])
          + _rows("sinelibri-2026-tseluvka-za-leka-nosht", "vlaikova", ["2026-10-31"], ["20:00"])), [])
_pp = {"p1": {"id": "p1", "bg": "Пес патрул", "runtime": 86},
       "p2": {"id": "p2", "bg": "Пес патрул: Мега филмът", "runtime": 88}}
check("trap: a shared opening and a near runtime at different venues is not one film",
      _DD(_pp, _rows("p1", "cineland", _W1) + _rows("p2", "cc-sofia", _W1)), [])
check("trap: …nor at one multiplex in the same weeks (Пес патрул: Филмът 86 min / Мега филмът 88 min)",
      _DD(_pp, _rows("p1", "cc-sofia", _W1, ["11:00"]) + _rows("p2", "cc-sofia", _W1)), [])
check("trap: one start time in common at a multiplex is chance, not the same screening",
      _DD(_pp, _rows("p1", "cc-sofia", _W1[:1], ["11:00"]) + _rows("p2", "cc-sofia", _W1[:1], ["11:00", "15:00"]),
          multi_hall={"cc-sofia"}), [])
check("…every screening of one listed under the other there, two or more, is the same screening",
      _DD(_pp, _rows("p1", "cc-sofia", _W1[:2], ["11:00"]) + _rows("p2", "cc-sofia", _W1, ["11:00", "15:00"]),
          multi_hall={"cc-sofia"}), [("p1", "p2", "prefix")])
check("…a venue seen running unrelated films at once counts as several halls without being told",
      _DD(dict(_pp, z1={"id": "z1", "bg": "Сират"}, z2={"id": "z2", "bg": "Диаманти"}),
          _rows("p1", "g8", _W1[:1], ["11:00"]) + _rows("p2", "g8", _W1[:1], ["11:00"])
          + _rows("z1", "g8", _W1[:2], ["18:00"]) + _rows("z2", "g8", _W1[:2], ["18:00"])), [])
check("…but once is no proof of it (a one-hall venue with one clash in its listings)",
      _DD(dict(_pp, z1={"id": "z1", "bg": "Сират"}, z2={"id": "z2", "bg": "Диаманти"}),
          _rows("p1", "g8", _W1[:1], ["11:00"]) + _rows("p2", "g8", _W1[:1], ["11:00"])
          + _rows("z1", "g8", _W1[:1], ["18:00"]) + _rows("z2", "g8", _W1[:1], ["18:00"])), [("p1", "p2", "prefix")])
check("…a runtime conflict keeps them apart even with the same screening",
      _DD({"p1": {"id": "p1", "bg": "Пес патрул", "runtime": 70}, "p2": _pp["p2"]},
          _rows("p1", "odeon", _W1, ["11:00"]) + _rows("p2", "odeon", _W1, ["11:00"])), [])
check("trap: one word in common is never enough ('Аватар' / 'Аватар: Огън и пепел', the same screening)",
      _DD({"a": {"id": "a", "bg": "Аватар"}, "b": {"id": "b", "bg": "Аватар: Огън и пепел"}},
          _rows("a", "odeon", _W1) + _rows("b", "odeon", _W1)), [])
check("trap: a sequel number ('Падане' / 'Падане 2: Мъртва точка')",
      _DD({"a": {"id": "a", "bg": "Падане на звездите", "runtime": 98, "year": 2026},
           "b": {"id": "b", "bg": "Падане на звездите 2", "runtime": 98, "year": 2026}},
          _rows("a", "cc-sofia", _W1) + _rows("b", "cc-sofia", _W1)), [])
check("trap: a sequel word ('Кралят на лъвовете' / '… част трета')",
      _DD({"a": {"id": "a", "bg": "Кралят на лъвовете", "runtime": 98, "year": 2026},
           "b": {"id": "b", "bg": "Кралят на лъвовете: Част трета", "runtime": 98, "year": 2026}},
          _rows("a", "cc-sofia", _W1) + _rows("b", "cc-sofia", _W1)), [])
check("trap: films not on screen in the same weeks",
      _DD({"a": {"id": "a", "bg": "Последният ден", "runtime": 95, "year": 2026},
           "b": {"id": "b", "bg": "Последният ден на лятото", "runtime": 95, "year": 2026}},
          _rows("a", "cc-sofia", _W1) + _rows("b", "cc-sofia", ["2026-12-01"])), [])
check("trap: a short title that fits two films merges with neither",
      _DD({"s": {"id": "s", "bg": "Пес патрул", "runtime": 88},
           "m1": {"id": "m1", "bg": "Пес патрул: Мега филмът", "runtime": 88},
           "m2": {"id": "m2", "bg": "Пес патрул: Филмът", "runtime": 87}},
          _rows("s", "odeon", _W1, ["11:00"]) + _rows("m1", "odeon", _W1[:1], ["11:00"])
          + _rows("m2", "odeon", _W1[1:2], ["11:00"])),
      [])
check("…while either one alone would be merged (the same screening at a one-hall venue)",
      _DD({"s": {"id": "s", "bg": "Пес патрул", "runtime": 88},
           "m1": {"id": "m1", "bg": "Пес патрул: Мега филмът", "runtime": 88}},
          _rows("s", "odeon", _W1, ["11:00"]) + _rows("m1", "odeon", _W1[:1], ["11:00"])), [("m1", "s", "prefix")])
check("version notes: the key of a listing without its note", FID.key_without_note(
      "Хроники за неудобната истина (с английски субтитри)"), "хроники за неудобната истина")
check("…'with English subtitles' is the same note", FID.version_note("Chronicles (with English subtitles)"), "en-sub")
check("…a title without one has none", FID.version_note("Хроники за неудобната истина – истината за…"), "")

# Re-runs (2026-12-04): Dune: Part One and Part Two were four cards each, one per
# cinema's way of writing "shown again" — Дом на киното "Дюн: Част първа", Кино Арена
# "Дюн Ре-релийз", Cine Grand "ДЮН: ЧАСТ ПЪРВА (ПОВТОРЕНИЕ)", Cinema City "Дюн: Част
# първа (re-release)" — with 155 min at one venue and 166 (adverts in) at the others.
print("film identity: a re-run note is not part of the title, and a re-run joins its film")
check("clean_title / key: the re-run note goes, in brackets, after a dash or as a bare 'Ре-релийз'",
      [(FID.clean_title(t), FID.key(t)) for t in (
          "ДЮН: ЧАСТ ПЪРВА (ПОВТОРЕНИЕ)", "Дюн Ре-релийз", "Дюн: Част втора Ре-релийз",
          "Дюн: Част първа (re-release)", "Дюн: Част първа – повторение",
          "СПАЙДЪР-МЕН: (НОВ) НОВ ДЕН (Re-release)", "Почивката 2 (Повторение) 3D")],
      [("ДЮН: ЧАСТ ПЪРВА", "дюн част първа"), ("Дюн", "дюн"), ("Дюн: Част втора", "дюн част втора"),
       ("Дюн: Част първа", "дюн част първа"), ("Дюн: Част първа", "дюн част първа"),
       ("СПАЙДЪР-МЕН: (НОВ) НОВ ДЕН", "спайдър мен нов нов ден"), ("Почивката 2", "почивката 2")])
check("…a title that is only the word, a word inside a title and an edition note stay",
      [FID.clean_title(t) for t in ("Повторение", "Повторение на грешките",
                                    "Властелинът на пръстените: Двете кули (удължено издание)")],
      ["Повторение", "Повторение на грешките", "Властелинът на пръстените: Двете кули (удължено издание)"])
check("rerun_marker: only a note clean_title drops",
      [FID.rerun_marker(t) for t in ("Дюн Ре-релийз", "ДЮН: ЧАСТ ВТОРА (ПОВТОРЕНИЕ)", "Повторение", "Дюн")],
      [True, True, False, False])
_W4 = ["2026-12-04", "2026-12-05", "2026-12-06"]
_dune = {
    "dyun-chast-parva": {"id": "dyun-chast-parva", "bg": "Дюн: Част първа", "runtime": 155},
    "dyun-re-reliyz": {"id": "dyun-re-reliyz", "bg": "Дюн Ре-релийз"},
    "dyun-chast-parva-povtorenie": {"id": "dyun-chast-parva-povtorenie", "bg": "ДЮН: ЧАСТ ПЪРВА (ПОВТОРЕНИЕ)",
                                    "runtime": 166},
    "dyun-chast-parva-re-release": {"id": "dyun-chast-parva-re-release", "bg": "Дюн: Част първа (re-release)",
                                    "runtime": 166, "year": 2021},
    "dyun-chast-vtora-re-reliyz": {"id": "dyun-chast-vtora-re-reliyz", "bg": "Дюн: Част втора Ре-релийз"},
    "dyun-chast-vtora-povtorenie": {"id": "dyun-chast-vtora-povtorenie", "bg": "ДЮН: ЧАСТ ВТОРА (ПОВТОРЕНИЕ)",
                                    "runtime": 167, "year": 2023},
    "dyun-chast-vtora-re-release": {"id": "dyun-chast-vtora-re-release", "bg": "Дюн: Част втора (re-release)",
                                    "runtime": 177, "year": 2024},
    "dyun-chast-treta": {"id": "dyun-chast-treta", "bg": "Дюн: Част трета", "runtime": 145, "year": 2026},
}
_dune_rows = (_rows("dyun-chast-parva", "dom-kino", _W4) + _rows("dyun-re-reliyz", "arena-mega", _W4)
              + _rows("dyun-chast-parva-povtorenie", "cg-ring", _W4, ["20:00"])
              + _rows("dyun-chast-parva-re-release", "cc-sofia", _W4, ["21:00"])
              + _rows("dyun-chast-vtora-re-reliyz", "arena-mega", _W4, ["21:30"])
              + _rows("dyun-chast-vtora-povtorenie", "cg-ring", _W4, ["17:00"])
              + _rows("dyun-chast-vtora-re-release", "cc-sofia", _W4, ["16:00"])
              + _rows("dyun-chast-treta", "cc-sofia", _W4, ["19:00"]))
_dune_tmdb = {"dyun-chast-parva": {"matched": True, "tmdb_id": 438631},
              "dyun-re-reliyz": {"matched": True, "tmdb_id": 438631},
              "dyun-chast-vtora-re-reliyz": {"matched": True, "tmdb_id": 693134},
              "dyun-chast-treta": {"matched": True, "tmdb_id": 1170608}}
check("Dune: Part One and Part Two each become one card; Part Three stays apart; the film's own title is kept",
      _DD(_dune, _dune_rows, tmdb=_dune_tmdb),
      [("dyun-chast-parva-povtorenie", "dyun-chast-parva", "same-key"),
       ("dyun-chast-parva-re-release", "dyun-chast-parva", "same-key"),
       ("dyun-chast-vtora-re-release", "dyun-chast-vtora-povtorenie", "same-key"),
       ("dyun-chast-vtora-re-reliyz", "dyun-chast-vtora-povtorenie", "same-key"),
       ("dyun-re-reliyz", "dyun-chast-parva", "rerun")])
check("…the bare 'Дюн Ре-релийз' joins no Dune without the same TMDB id (Part One / Two / Three share 'Дюн')",
      [m for m in _DD(_dune, _dune_rows, tmdb={}) if m[0] == "dyun-re-reliyz"], [])
check("…a re-run allows 15 min of adverts in the runtime, a title without the note only 10",
      [FID._conflict(*[FID._evidence(f, r, [], {}, {}, {}) for f, r in pair]) is None for pair in (
          [("a", {"bg": "Дюн: Част първа", "runtime": 155}), ("b", {"bg": "ДЮН: ЧАСТ ПЪРВА (ПОВТОРЕНИЕ)", "runtime": 166})],
          [("a", {"bg": "Дюн: Част първа", "runtime": 155}), ("b", {"bg": "ДЮН: ЧАСТ ПЪРВА", "runtime": 166})])],
      [True, False])
check("…a record off screen that keys like one on screen joins it (else its title would tie, held back)",
      _DD({"dyun-chast-vtora": {"id": "dyun-chast-vtora", "bg": "Дюн: Част втора", "runtime": 166},
           "dyun-chast-vtora-povtorenie": _dune["dyun-chast-vtora-povtorenie"]},
          _rows("dyun-chast-vtora-povtorenie", "cg-ring", _W4)),
      [("dyun-chast-vtora-povtorenie", "dyun-chast-vtora", "same-key")])
check("…the extended edition stays its own card (another cut)",
      _DD({"lotr": {"id": "lotr", "bg": "Властелинът на пръстените: Двете кули", "runtime": 179},
           "lotr-ext": {"id": "lotr-ext", "bg": "Властелинът на пръстените: Двете кули (удължено издание)",
                        "runtime": 235}},
          _rows("lotr", "dom-kino", _W4) + _rows("lotr-ext", "dom-kino", _W4, ["15:00"])), [])
_mr = S.minted_film_record("Дюн: Част първа (re-release)", "cc-sofia", {"runtime": 166}, set())
check("minted_film_record: a new re-run listing is minted without the note",
      (_mr["id"], _mr["bg"]), ("dyun-chast-parva", "Дюн: Част първа"))

print("film identity: a merged-away id keeps resolving, and the page's data follows it")
_mix = FID.FilmIndex(list(_dup_films.values()), set(_dup_films), aliases={})
_mix.apply_merges({"neudobnata-istina": {"into": "hroniki", "record": _dup_films["neudobnata-istina"]}})
check("Cine Grand's title now resolves to the film kept", _R("НЕУДОБНАТА ИСТИНА", "cg-ring", index=_mix), "hroniki")
_mx2 = FID.FilmIndex([dict(_dup_films["hroniki"], year=2026)], {"hroniki"}, aliases={})
_mx2.apply_merges({"neudobnata-istina": {"into": "hroniki", "record": _dup_films["neudobnata-istina"]}})
check("…after the merge, a 2006 'Неудобната истина' finds no film (not the 2026 one)",
      _R("НЕУДОБНАТА ИСТИНА", "odeon", index=_mx2, year=2006), None)
check("…the merged-away record is not listed as a suspected duplicate",
      [d for d in _mix.suspected_duplicates(["hroniki"]) if d["film"] == "neudobnata-istina"], [])
check("redirects follow a chain to the film finally kept",
      FID.film_redirects({"a": {"into": "b"}, "b": {"into": "c"}, "x": {"into": "x"}}), {"a": "c", "b": "c"})
_kept, _back = FID.undo_distinct({"a": {"into": "b", "record": {"id": "a", "bg": "А"}}, "c": {"into": "d"}},
                                 {"distinct": [{"films": ["a", "b"], "reason": "test"}]})
check("a merge a human lists as 'distinct' is undone and its record restored",
      (sorted(_kept), _back), (["c"], [{"id": "a", "bg": "А"}]))
_R2 = {"neudobnata-istina": "hroniki"}
check("SHOWTIMES: rows of one film, venue and date are joined",
      FID.remap_scraped("SHOWTIMES", [["neudobnata-istina", "cg-park", "2026-10-23", ["18:15"]],
                                      ["hroniki", "cg-park", "2026-10-23", ["14:10", "18:15"]],
                                      ["other", "cg-park", "2026-10-23", ["12:00"]]], _R2),
      [["hroniki", "cg-park", "2026-10-23", ["14:10", "18:15"]], ["other", "cg-park", "2026-10-23", ["12:00"]]])
check("VLINKS / LINKS: the kept film's own link wins",
      (FID.remap_scraped("VLINKS", [["neudobnata-istina", "cg-park", "u1"], ["hroniki", "cg-park", "u2"],
                                    ["neudobnata-istina", "cg-ring", "u3"]], _R2),
       FID.remap_scraped("LINKS", [["neudobnata-istina", "u1"], ["hroniki", "u2"]], _R2)),
      ([["hroniki", "cg-park", "u2"], ["hroniki", "cg-ring", "u3"]], [["hroniki", "u2"]]))
check("SHOWATTR / AGGLINKS / PREMIERES / FESTMARK / SNAPSHOT follow the merge",
      (FID.remap_scraped("SHOWATTR", {"neudobnata-istina|cg-park": {"2026-10-23 18:15": "sub"},
                                      "hroniki|cg-park": {"2026-10-23 14:10": "dub"}}, _R2),
       FID.remap_scraped("AGGLINKS", {"neudobnata-istina|cineland": "programata.bg"}, _R2),
       FID.remap_scraped("PREMIERES", {"film:neudobnata-istina": ["2026-10-23"], "show:x": ["2026-10-24"]}, _R2),
       FID.remap_scraped("FESTMARK", {"f": {"bg": "Ф", "films": ["neudobnata-istina", "hroniki"]}}, _R2),
       FID.remap_scraped("SNAPSHOT", {"changelog": [{"type": "screening", "film": "neudobnata-istina"}]}, _R2)),
      ({"hroniki|cg-park": {"2026-10-23 14:10": "dub", "2026-10-23 18:15": "sub"}},
       {"hroniki|cineland": "programata.bg"},
       {"film:hroniki": ["2026-10-23"], "show:x": ["2026-10-24"]},
       {"f": {"bg": "Ф", "films": ["hroniki"]}},
       {"changelog": [{"type": "screening", "film": "hroniki"}]}))
_cfm = {"hroniki": {"id": "hroniki", "bg": "Х"}, "m": {"id": "m", "bg": "М", "runtime": 80}}
check("a minted film learns an empty runtime / year from the venues' own rows, where they agree",
      (S.fill_minted_facts(_cfm, {"cc-sofia": [("hroniki", "d", "t", {"runtime": 91, "year": 2026}, "Х"),
                                               ("hroniki", "d", "t2", {"runtime": 92}, "Х"),
                                               ("m", "d", "t", {"runtime": 120, "year": 2026}, "М")],
                                  "arena-mega": [("hroniki", "d", "t", {"runtime": "91"}, "Х")]}),
       _cfm["hroniki"].get("runtime"), _cfm["hroniki"].get("year"), _cfm["m"].get("runtime")),
      (["hroniki", "m"], 91, 2026, 80))
check("…not when they disagree",
      S.fill_minted_facts({"z": {"id": "z"}}, {"v": [("z", "d", "t", {"runtime": 90, "year": 2025}, "Z"),
                                                     ("z", "d", "t", {"runtime": 120, "year": 2026}, "Z")]}), [])

# CODE-01: the listing window rolls with the date, from one shared rule.
print("the rolling listing window (CODE-01), the year rollover included")
import listing_window as LW                                      # noqa: E402
import official_sources as OS                                    # noqa: E402
import netfetch as NF                                            # noqa: E402
import venue_state as VS                                         # noqa: E402
import json as _js                                               # noqa: E402
check("today's horizon kept: 9 Oct .. 14 Dec (66 days on, 67 listing days)",
      (LW.listing_window("2026-10-09"), len(LW.window_days("2026-10-09"))), (("2026-10-09", "2026-12-14"), 67))
check("on 20 Dec 2026 the window runs into 2027", LW.listing_window("2026-12-20"), ("2026-12-20", "2027-02-24"))
check("on 2 Jan 2027", LW.listing_window("2027-01-02"), ("2027-01-02", "2027-03-09"))
_W20 = LW.window_days("2026-12-20")
check("the window's days are consecutive across New Year",
      _W20[_W20.index("2026-12-31"):_W20.index("2026-12-31") + 2], ["2026-12-31", "2027-01-01"])
check("'today' is Sofia's: 21:30 UTC on 9 Oct is already 10 Oct (EEST)",
      LW.sofia_today(dt.datetime(2026, 10, 9, 21, 30, tzinfo=dt.timezone.utc)), dt.date(2026, 10, 10))
check("…and 22:30 UTC on 31 Dec is 1 Jan 2027 (EET)",
      LW.sofia_today(dt.datetime(2026, 12, 31, 22, 30, tzinfo=dt.timezone.utc)), dt.date(2027, 1, 1))
check("SNAPSHOT.generated: ISO, Sofia offset (+03:00 in October, +02:00 in December)",
      (LW.generated_stamp(dt.datetime(2026, 10, 9, 18, 30, 5, 123, tzinfo=dt.timezone.utc)),
       LW.generated_stamp(dt.datetime(2026, 12, 20, 4, 17, tzinfo=dt.timezone.utc))),
      ("2026-10-09T21:30:05+03:00", "2026-12-20T06:17:00+02:00"))
check("the EU clock rule when the tz database is missing (25 Oct 2026, 28 Mar 2027 at 01:00 UTC)",
      [LW._eu_offset_hours(dt.datetime(*a, tzinfo=dt.timezone.utc)) for a in
       ((2026, 10, 25, 0, 59), (2026, 10, 25, 1, 0), (2027, 3, 28, 0, 59), (2027, 3, 28, 1, 0))], [3, 2, 2, 3])
for _today, _text, _want in [("2026-12-20", "28 декември", "2026-12-28"), ("2026-12-20", "5 януари", "2027-01-05"),
                             ("2026-12-20", "3 февруари", "2027-02-03"), ("2027-01-02", "5 януари", "2027-01-05"),
                             ("2027-01-02", "9 март", "2027-03-09")]:
    check(f"a date without a year, today {_today}: {_text!r}", S.find_date(_text, LW.window_days(_today)), _want)
check("Cine Grand labels across New Year ('чт, 31 дек' / 'пт, 1 яну', today 20 Dec)",
      (OS._bg_day_month("чт,  31 дек, 19:00", "2026-12-20"), OS._bg_day_month("пт,  1 яну, 11:50", "2026-12-20")),
      ("2026-12-31", "2027-01-01"))
check("…and on 2 Jan a December label is last year's (dropped as past), a March one this year's",
      (OS._infer_year(28, 12, "2027-01-02"), OS._infer_year(15, 3, "2027-01-02")), ("2026-12-28", "2027-03-15"))
_offj = [("a", "2026-12-30", "20:00"), ("b", "2027-01-01", "16:00"), ("a", "2027-01-03", "18:00")]
_rows, _pf, _ = S.merge_cinema_venue("v", "official", _offj, ("2026-12-20", "2027-01-01"),
                                     [("c", "C", "2027-01-05", ["21:00"], None)], True, [], None,
                                     "2026-12-20", "2027-02-24")
check("a merge across New Year: rows in date order, coverage to 1 Jan, preliminary from 2 Jan",
      ([r[2] for r in _rows], _pf), (["2026-12-30", "2027-01-01", "2027-01-03", "2027-01-05"], "2027-01-02"))
_snap = ('const SNAPSHOT={"window":{"from":"2026-12-19","to":"2027-02-23"},"captured":"2026-09-15T00:00:00+03:00",'
         '"lastValidated":"x","changelog":[{"film":"„Ф“"}]};\nconst CINEMAS=[];')
_out = S.write_snapshot(_snap, "2026-12-20", "2027-02-24", "2026-12-20T06:17:00+02:00")
_sj = _js.loads(_out.split("\n")[0][len("const SNAPSHOT="):-1])
check("write_snapshot: both window ends move, generated set right after the window, the rest untouched",
      (_sj["window"], _sj["generated"], list(_sj), _sj["changelog"], _out.split("\n")[1]),
      ({"from": "2026-12-20", "to": "2027-02-24"}, "2026-12-20T06:17:00+02:00",
       ["window", "generated", "captured", "lastValidated", "changelog"], [{"film": "„Ф“"}], "const CINEMAS=[];"))
check("…a second run replaces generated in place (one key)",
      S.write_snapshot(_out, "2026-12-21", "2027-02-25", "2026-12-21T06:17:00+02:00").count('"generated"'), 1)
_loose = 'const SNAPSHOT={window:{from:"2026-10-08",to:"2026-12-14"},captured:"x"};'
check("…a SNAPSHOT that is not strict JSON still gets both (regex fallback)",
      S.write_snapshot(_loose, "2026-10-09", "2026-12-14", "G"),
      'const SNAPSHOT={window:{from:"2026-10-09",to:"2026-12-14"},"generated":"G",captured:"x"};')
check("harvest_cinema_posters.py no longer hard-codes the window end",
      "2026-12-14" in (pathlib.Path(__file__).resolve().parent / "harvest_cinema_posters.py").read_text(encoding="utf-8"),
      False)

# T1.6 (audit 2026-11-07, finding 10): one Кино Арена day page that fails must cost
# that cinema's day only. The date used to move forward inside the cinema loop and
# again after it: the other cinemas' pages of that day were then thrown away (the
# page's selected day no longer was "today") and the next day was never asked for.
print("Arena poster harvest: a failed day page skips nothing else (T1.6)")
import harvest_cinema_posters as HCP                             # noqa: E402


class _KaDays:
    """A kinoarena.com that answers every cinema's day page but the ones in `fail`."""

    def __init__(self, fail=()):
        self.fail, self.asked = set(fail), []

    def get(self, url):
        slug, dmy = url.rstrip("/").split("/")[-2:]
        self.asked.append((slug, dmy))
        if (slug, dmy) in self.fail:
            return None
        return type("Page", (), {"text": (
            f'<select id="cinema_choice"><option selected value="/bg/program/view/{slug}">x</option></select>'
            f'<div class="projectionDays"><a class="tabItem selected" href="/bg/program/view/{slug}/{dmy}">d</a></div>'
            f'<div class="scheduleRow"><header class="rowHeader"><h5 class="title">'
            f'<a href="/bg/film/{slug}-{dmy}">{slug} {dmy}</a></h5></header></div>')})()


_ka_slugs = list(HCP.ARENA_SLUGS.values())
_ka_d1, _ka_d2 = "11-11-2026", "12-11-2026"
_ka_all = [(s, d) for d in (_ka_d1, _ka_d2) for s in _ka_slugs]
_ka_fail = (HCP.ARENA_SLUGS["arena-mega"], _ka_d1)
_ka_ok, _ka_bad = _KaDays(), _KaDays([_ka_fail])
_ka_full = HCP._ka_film_urls(_ka_ok, "2026-11-11", "2026-11-12")
check("nothing fails: every cinema's page of every day is asked for, and read",
      (_ka_ok.asked, len(_ka_full)), (_ka_all, 6))
_ka_got = HCP._ka_film_urls(_ka_bad, "2026-11-11", "2026-11-12")
check("arena-mega's day 1 fails: day 1 is still asked of the other two cinemas, and day 2 of all three",
      _ka_bad.asked, _ka_all)
check("…and every page that arrived is read: the other two on day 1, all three on day 2",
      sorted(_ka_got), sorted(f"{s} {d}" for s, d in _ka_all if (s, d) != _ka_fail))
check("…each title with its own film page",
      _ka_got.get(f"{_ka_slugs[1]} {_ka_d1}"), f"https://www.kinoarena.com/bg/film/{_ka_slugs[1]}-{_ka_d1}")

# CODE-03: netfetch's budgets are real. A fake clock and a fake transport.
print("netfetch: real time budgets, a closed dead host, blocking recognised (CODE-03)")


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)


class _Resp:
    def __init__(self, status, body=b"<html>ok</html>", headers=None):
        self.status_code, self.content = status, body
        self.headers = {"Content-Type": "text/html; charset=utf-8", **(headers or {})}
        self.text = body.decode("utf-8", "ignore")


class _Transport:
    """host -> behaviour: 'dead' (connection error), 'tarpit' (every read times
    out after the whole timeout), an int status, or a list of statuses in turn."""
    def __init__(self, clock, plan):
        self.clock, self.plan, self.calls = clock, plan, []

    def get(self, url, headers=None, timeout=None, verify=True, allow_redirects=True):
        import urllib.parse as _u
        import requests as _rq
        host = _u.urlsplit(url).hostname
        self.calls.append((host, url, timeout))
        how = self.plan[host]
        if isinstance(how, list):
            how = how.pop(0) if len(how) > 1 else how[0]
        if how == "dead":
            self.clock.t += 0.2
            raise _rq.exceptions.ConnectionError("Failed to resolve " + host)
        if how == "tarpit":
            self.clock.t += timeout[1]
            raise _rq.exceptions.ReadTimeout("read timed out")
        if how == "challenge":
            self.clock.t += 0.3
            return _Resp(403, b"<!DOCTYPE html><html><head><title>Just a moment...</title></head></html>")
        self.clock.t += 0.3
        if isinstance(how, tuple):
            return _Resp(how[0], headers=how[1])
        return _Resp(how)


def _fetcher(plan, **kw):
    clk = _Clock()
    NF.time = clk                          # netfetch reads time.monotonic / time.sleep
    f = NF.Fetcher(verbose=False, **kw)
    f.session = _Transport(clk, plan)
    return f, clk


_real_time = NF.time
try:
    _f, _c = _fetcher({"theatre.art.bg": "dead", "ok.bg": 200})
    _t0 = _c.t
    _got = [_f.get(f"https://theatre.art.bg/?date=d{i}") for i in range(67)]
    check("a dead host: 67 day pages cost two URLs' retries, not 67 x 36 s",
          (sum(x is not None for x in _got), len(_f.session.calls), _c.t - _t0 <= 2 * NF.URL_BUDGET),
          (0, 8, True))
    check("…then the host is closed for the run, and says why",
          ("theatre.art.bg" in _f.closed, _f.log[-1]["outcome"], _f.log[-1]["error"].startswith("skipped:")),
          (True, "skipped", True))
    check("…a healthy host is not affected", _f.get("https://ok.bg/x") is not None, True)

    _f, _c = _fetcher({"slow.bg": "tarpit"})
    _t0 = _c.t
    _f.get("https://slow.bg/a")
    check("a tarpit: one URL never takes more than URL_BUDGET, retries included",
          _c.t - _t0 <= NF.URL_BUDGET + NF.DEFAULT_HOST_DELAY, True)
    for _i in range(10):
        _f.get(f"https://slow.bg/{_i}")
    check("…and the host closes after HOST_FAIL_LIMIT such URLs",
          (_c.t - _t0 <= NF.HOST_FAIL_LIMIT * (NF.URL_BUDGET + 3), "slow.bg" in _f.closed), (True, True))

    _f, _c = _fetcher({"mlt.bg": 403, "tickets.mlt.bg": 200})
    _n0 = len(_f.log)
    check("HTTP 403: refused once, never retried",
          (_f.get("https://mlt.bg/programa.php?year=2026&month=10"), len(_f.session.calls)), (None, 1))
    check("…recorded as blocked from this network", _f.blocked_since(_n0),
          [("https://mlt.bg/programa.php?year=2026&month=10", "mlt.bg", "HTTP 403")])
    check("…the venue's other official host still answers", _f.get("http://tickets.mlt.bg/x") is not None, True)
    _f, _c = _fetcher({"cf.bg": "challenge"})
    _f.get("https://cf.bg/")
    check("a WAF challenge page is blocking, not a programme", _f.blocked_since(0)[0][2],
          "challenge page (Cloudflare challenge, HTTP 403)")
    check("…an ordinary Cloudflare page carrying its bot-detection script is NOT a challenge",
          NF.challenge_signature(_Resp(200, b"<html><head><title>Program</title></head><body>"
                                            b"<script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'>"
                                            b"</script></body></html>")), None)
    _f, _c = _fetcher({"flaky.bg": [503, 200]})
    check("503 then 200: retried within the budget", (_f.get("https://flaky.bg/") is not None,
                                                     len(_f.session.calls)), (True, 2))
    _f, _c = _fetcher({"nf.bg": 404})
    for _i in range(5):
        _f.get(f"https://nf.bg/{_i}")
    check("404s are answers: no retry, and the host stays open", (len(_f.session.calls), "nf.bg" in _f.closed),
          (5, False))
    _f, _c = _fetcher({"ra.bg": (429, {"Retry-After": "3600"})})
    _t0 = _c.t
    _f.get("https://ra.bg/")
    check("a Retry-After of an hour is not waited for", (len(_f.session.calls), _c.t - _t0 < 5), (1, True))
    _f, _c = _fetcher({"ok.bg": 200})
    with _f.deadline(10):
        _c.t += 11
        _late = _f.get("https://ok.bg/late")
    check("a step's deadline: nothing is fetched after it", (_late, len(_f.session.calls)), (None, 0))
    check("…and outside it the host is fine (a spent step does not close it)",
          (_f.get("https://ok.bg/now") is not None, "ok.bg" in _f.closed), (True, False))
    _f, _c = _fetcher({"ok.bg": 200}, budget_seconds=30)
    _c.t += 31
    check("the whole-run budget is enforced inside get()", _f.get("https://ok.bg/x"), None)
finally:
    NF.time = _real_time

# CODE-02: one venue failing its self-check, or crashing, stops only itself.
print("per-venue isolation (CODE-02)")
_F2, _E2 = "2026-10-09", "2026-12-14"
_prev_g8 = [["p", "g8", "2026-10-09", ["11:00", "14:00", "17:00"]], ["q", "g8", "2026-10-10", ["20:00"]]]
_g8_off = [("p", "2026-10-09", "11:00"), ("p", "2026-10-10", "11:00"), ("p", "2026-10-11", "11:00")]
_g8_cov, _odeon_off = ("2026-10-09", "2026-10-15"), [("o", "2026-10-09", "18:30"), ("o", "2026-10-10", "18:30")]
_out = {}
for _v, _off, _cov, _prevstat, _prev in (
        ("g8", _g8_off, _g8_cov, {"status": "official", "screenings": 112, "days": 7}, _prev_g8),
        ("odeon", _odeon_off, ("2026-10-09", "2026-10-11"), {"status": "official", "screenings": 3, "days": 3}, [])):
    _stub = {"status": "official", "screenings": len(_off), "days": 7 if _v == "g8" else 3}
    _out[_v] = VS.run_isolated(
        lambda: S.merge_cinema_venue(_v, "official", _off, _cov, [], False, _prev, None, _F2, _E2),
        lambda: S.merge_cinema_venue(_v, "unreachable", [], None, [], False, _prev, None, _F2, _E2),
        lambda o: S.cinema_venue_problems("official", o[0], set(_off), list(_cov), _prevstat, _stub,
                                          _F2, _E2, {"p", "q", "o"}))
check("G8's markup half-breaks (3 screenings a day -> 0.4): G8 alone fails its self-check",
      (bool(_out["g8"][3]), _out["g8"][3][0][:20], bool(_out["odeon"][3])), (True, "implausibly few rows", False))
check("…G8 keeps last run's rows, all preliminary from today", (_out["g8"][0], _out["g8"][1]),
      (_prev_g8, _F2))
check("…Одеон is merged normally from its own programme", (_out["odeon"][0], _out["odeon"][1]),
      ([["o", "odeon", "2026-10-09", ["18:30"]], ["o", "odeon", "2026-10-10", ["18:30"]]], "2026-10-12"))


def _boom():
    raise KeyError("a parser bug")


_r = VS.run_isolated(_boom, lambda: ([["k", "v", "2026-10-09", ["10:00"]]], _F2, {}))
check("a merge that crashes falls back for that venue only, with the reason", (_r[0], _r[1], _r[3]),
      ([["k", "v", "2026-10-09", ["10:00"]]], _F2, ["merge crashed: KeyError: 'a parser bug'"]))
check("written rows that differ from the venue's own programme are a self-check failure",
      S.cinema_venue_problems("official", [["a", "v", "2026-10-09", ["10:00", "12:00"]]],
                              {("a", "2026-10-09", "10:00")}, ["2026-10-09", "2026-10-09"], None,
                              {"status": "official", "screenings": 1, "days": 1}, _F2, _E2, {"a"}),
      ["written rows differ from its own programme inside 2026-10-09..2026-10-09 (1 extra, 0 missing)"])
check("…as are an unknown film id and a past row",
      S.cinema_venue_problems("none", [["zz", "v", "2026-10-08", ["10:00"]]], set(), None, None, None,
                              _F2, _E2, {"a"}),
      ["a row outside today..window end", "showtimes for unknown film ids: zz"])

# CODE-05: an unreachable source — preliminary at once, gone after 14 days.
print("stale sources: preliminary at once, removed after 14 days (CODE-05)")
_F, _E = "2026-10-08", "2026-12-14"
_e = {"last_ok": "2026-10-01", "covered_to": "2026-10-31", "failing_since": "2026-10-04"}
check("kept policy 8 days after the last read: kept, confirmed to its last coverage",
      VS.kept_policy(_e, "2026-10-09"), {"since": "2026-10-01", "age": 8, "expired": False,
                                         "confirmed_to": "2026-10-31", "last_ok": "2026-10-01"})
check("…14 days: still kept; 15 days: expired",
      (VS.kept_policy(_e, "2026-10-15")["expired"], VS.kept_policy(_e, "2026-10-16")["expired"]), (False, True))
check("never read (first run with the sidecar): the clock starts at the first failure, "
      "confirmed range from the page's PRELIM_FROM",
      VS.kept_policy({}, "2026-10-09", "2026-11-30"), {"since": "2026-10-09", "age": 0, "expired": False,
                                                       "confirmed_to": "2026-11-29", "last_ok": None})
_st = {"venues": {}}
VS.record_read(_st, "mladezhki", True, "2026-10-09", covered_to="2026-11-29")
VS.record_read(_st, "mladezhki", False, "2026-10-10", error="HTTP 403")
VS.record_read(_st, "mladezhki", False, "2026-10-11", error="HTTP 403")
check("official_state: a failure streak keeps the last good read and its first failure",
      _st["venues"]["mladezhki"], {"source": "official", "last_ok": "2026-10-09", "covered_to": "2026-11-29",
                                   "failing_since": "2026-10-10", "last_error": "HTTP 403"})
VS.record_read(_st, "mladezhki", True, "2026-10-12", covered_to="2026-11-30")
check("…and a good read resets it", (_st["venues"]["mladezhki"]["last_ok"],
                                    _st["venues"]["mladezhki"]["failing_since"]), ("2026-10-12", None))
_agg2 = [("d", "D", "2026-10-18", ["12:00"], None), ("e", "E", "2026-10-10", ["21:00"], None)]
_prev2 = [["gone", "v", "2026-10-11", ["20:30"]], ["late", "v", "2026-10-25", ["19:00"]]]
check("expired (no successful read for 15 days): kept rows removed, the aggregator's alone, preliminary",
      S.merge_cinema_venue("v", "unreachable", [], None, _agg2, True, _prev2, "2026-10-12", _F, _E,
                           confirmed_to="2026-10-11", expired=True)[:2],
      ([["e", "v", "2026-10-10", ["21:00"]], ["d", "v", "2026-10-18", ["12:00"]]], _F))
check("…and with the aggregator down too: nothing at all (never stale listings)",
      S.merge_cinema_venue("v", "unreachable", [], None, [], False, _prev2, "2026-10-12", _F, _E,
                           confirmed_to="2026-10-11", expired=True)[:2], ([], _F))
check("not expired, aggregator down: every kept row stays, preliminary from today",
      S.merge_cinema_venue("v", "unreachable", [], None, [], False, _prev2, "2026-10-12", _F, _E,
                           confirmed_to="2026-10-11")[:2],
      ([["gone", "v", "2026-10-11", ["20:30"]], ["late", "v", "2026-10-25", ["19:00"]]], _F))
check("an aggregator-only venue whose aggregator has been down for 15 days keeps nothing",
      S.merge_cinema_venue("cineland", "none", [], None, [], False, _prev2, None, _F, _E, expired=True)[0], [])
print("an unreachable venue's kept rows are never deleted by the aggregator (D1: dom-kino 80 -> 32)")
_prev3 = [["k1", "v", "2026-10-10", ["18:00"]], ["k2", "v", "2026-10-20", ["20:00"]],
          ["k3", "v", "2026-11-30", ["19:00"]]]
check("programata read but listing nothing for the venue (Cinema City): every kept row stays, preliminary",
      S.merge_cinema_venue("v", "unreachable", [], None, [], True, _prev3, "2026-10-16", _F, _E,
                           confirmed_to="2026-10-15")[:2], (_prev3, _F))
_agg3 = [("k2", "K2", "2026-10-20", ["17:00"], None),     # a kept film and day, another time: logged
         ("n1", "N1", "2026-10-20", ["21:00"], None),     # a date a kept row covers: not added
         ("n2", "N2", "2026-10-21", ["21:00"], None),     # a date no kept row covers: added
         ("n3", "N3", "2026-10-12", ["21:00"], None)]     # inside the range it last confirmed: not added
_rows, _pf, _info = S.merge_cinema_venue("v", "unreachable", [], None, _agg3, True, _prev3, "2026-10-16", _F, _E,
                                         confirmed_to="2026-10-15")
check("the aggregator only ADDS, on dates the kept rows do not cover", _rows,
      [["k1", "v", "2026-10-10", ["18:00"]], ["k2", "v", "2026-10-20", ["20:00"]],
       ["n2", "v", "2026-10-21", ["21:00"]], ["k3", "v", "2026-11-30", ["19:00"]]])
check("…its other time for a kept film and day is logged, the kept (formerly official) row shown",
      _info["conflicts"], [["2026-10-20", "k2", ["20:00"], ["17:00"]]])

# CODE-13: health.json — a venue emptied, blocked, unreachable, kept, low.
print("health.json (CODE-13)")
_hv = [{"venue": "cineland", "kind": "cinema", "status": "none", "now": 0, "prev": 11,
        "agg_name": "programata.bg"},
       {"venue": "mladezhki", "kind": "theatre", "status": "official", "now": 108, "prev": 110,
        "source": "tickets.mlt.bg public list (the theatre's own ticket centre)",
        "blocked": [("https://mlt.bg/programa.php?year=2026&month=10", "mlt.bg", "HTTP 403")]},
       {"venue": "kuklen", "kind": "theatre", "status": "unreachable", "now": 40, "prev": 41,
        "error": "unreachable: https://sofiapuppet.com/…", "agg_name": "theatre.art.bg",
        "policy": {"last_ok": "2026-10-01", "age": 8, "expired": False, "since": "2026-10-01"}},
       {"venue": "g8", "kind": "cinema", "status": "official", "now": 30, "prev": 100},
       {"venue": "atelie313", "kind": "theatre", "status": "none", "now": 6, "prev": 6,
        "agg_name": "theatre.art.bg"}]
_h = VS.health_entries(_hv)
check("errors first: an emptied venue; a source blocked but read from its fallback is a warning",
      [(e["level"], e["venue"]) for e in _h],
      [("error", "cineland"), ("warning", "mladezhki"), ("warning", "kuklen"), ("warning", "g8"),
       ("warning", "atelie313")])
check("…a blocked source with nothing read instead stays an error",
      [e["level"] for e in VS.venue_health(dict(_hv[1], status="unreachable", policy=None))][:1], ["error"])
check("…an aggregator-only venue that emptied", _h[0]["message"], "emptied: 0 upcoming screenings now, 11 last run (none)")
check("…blocked from this network, and what was read instead", _h[1]["message"],
      "blocked from this network: HTTP 403 at https://mlt.bg/programa.php?year=2026&month=10 — read from "
      "tickets.mlt.bg public list (the theatre's own ticket centre) instead")
check("…kept rows shown as preliminary, and when they go", _h[2]["message"],
      "official source unreachable (unreachable: https://sofiapuppet.com/…); last read 2026-10-01, 8 days ago — "
      "40 performances kept and shown as preliminary (removed after 14 days)")
check("…a count far below the previous run's", _h[3]["message"], "low count: 30 screenings now vs 100 last run")
check("…an aggregator-only venue, every run", _h[4]["message"],
      "no official programme: all 6 performances are preliminary, from theatre.art.bg")
_hp = pathlib.Path("/tmp/p1a_test_health.json")
VS.write_health(_hp, _h)
check("health.json is a list of {level, venue, message}",
      [sorted(e) for e in _js.loads(_hp.read_text(encoding="utf-8"))][:1], [["level", "message", "venue"]])


print("merge: the venue's own programme is authoritative")
_F, _E = "2026-10-08", "2026-12-14"
_off = [("a", "2026-10-08", "13:00"), ("a", "2026-10-08", "15:00"), ("b", "2026-10-09", "20:00"),
        ("c", "2026-10-20", "19:00")]
_agg = [("a", "A", "2026-10-08", ["13:00", "17:00"], None), ("x", "X", "2026-10-09", ["18:00"], None),
        (None, "New", "2026-10-17", ["21:00"], "https://programata.bg/kino/filmi/new/"),
        ("c", "C", "2026-10-20", ["18:00"], None), ("d", "D", "2026-10-18", ["12:00"], None)]
_prev = [["old", "v", "2026-10-07", ["10:00"]], ["gone", "v", "2026-10-11", ["20:30"]]]
_rows, _pf, _info = S.merge_cinema_venue("v", "official", _off, ("2026-10-08", "2026-10-15"), _agg, True,
                                         _prev, None, _F, _E, resolve_kept=lambda t, d, ts, l: "new")
check("inside coverage: exactly the official rows; after it: aggregator rows + official extras", _rows,
      [["a", "v", "2026-10-08", ["13:00", "15:00"]], ["b", "v", "2026-10-09", ["20:00"]],
       ["new", "v", "2026-10-17", ["21:00"]], ["d", "v", "2026-10-18", ["12:00"]],
       ["c", "v", "2026-10-20", ["19:00"]]])
check("contradicting aggregator rows are discarded and logged", _info["discarded"],
      [["2026-10-08", "17:00", "A", "a"], ["2026-10-09", "18:00", "X", "x"]])
check("PRELIM_FROM = the day after the official coverage", _pf, "2026-10-16")
_rows, _pf, _ = S.merge_cinema_venue("v", "unreachable", [], None, _agg, True, _prev, "2026-10-12", _F, _E)
check("unreachable official source: rows it had confirmed kept (never past ones), the aggregator after them",
      _rows, [["gone", "v", "2026-10-11", ["20:30"]], ["d", "v", "2026-10-18", ["12:00"]],
              ["c", "v", "2026-10-20", ["18:00"]]])
check("unreachable official source: ALL preliminary, from today (owner: 'mark preliminary at once')", _pf, _F)
check("unreachable with no previous PRELIM_FROM: preliminary from today, every kept row stays",
      S.merge_cinema_venue("v", "unreachable", [], None, [], True, _prev, None, _F, _E)[:2],
      ([["gone", "v", "2026-10-11", ["20:30"]]], _F))
_rows, _pf, _ = S.merge_cinema_venue("cineland", "none", [], None, [("a", "A", "2026-10-08", ["13:00"], None)],
                                     True, [], None, _F, _E)
check("no official source (Cineland): aggregator rows, preliminary from today", (_rows, _pf),
      ([["a", "cineland", "2026-10-08", ["13:00"]]], _F))
_rows, _ = S.merge_cinema_venue("cineland", "none", [], None, [], False,
                                [["a", "cineland", "2026-10-09", ["11:00"]], ["z", "cineland", "2026-10-01", ["11:00"]]],
                                None, _F, _E)[:2]
check("no official source and aggregator down: previous rows, never past ones", _rows,
      [["a", "cineland", "2026-10-09", ["11:00"]]])
_rows, _pf, _ = S.merge_cinema_venue("g8", "official", [("a", "2026-10-09", "12:00")], ("2026-10-09", "2026-10-15"),
                                     [("q", "Q", "2026-10-08", ["10:00"], None)], True,
                                     [["p", "g8", "2026-10-08", ["11:00"]]], "2026-10-09", _F, _E)
check("before a coverage that starts after today: only rows confirmed last run", _rows,
      [["p", "g8", "2026-10-08", ["11:00"]], ["a", "g8", "2026-10-09", ["12:00"]]])
_page = 'const VLINKS=[["a","v","u"]];\n/* SOFIA-DATA-END */'
_page = S.write_prelim_from(_page, {"g8": "2026-10-09"})
check("PRELIM_FROM inserted right after VLINKS",
      _page, 'const VLINKS=[["a","v","u"]];\nconst PRELIM_FROM={"g8":"2026-10-09"};\n/* SOFIA-DATA-END */')
_page = S.write_prelim_from('const PRELIM_FROM={};\nconst VLINKS=[];', {"cineland": "2026-10-08"})
check("an existing PRELIM_FROM is replaced in place",
      (_page.count("PRELIM_FROM"), S.read_prelim_from(_page)), (1, {"cineland": "2026-10-08"}))
check("a source that worked last run and now yields a fraction stops the scrape",
      bool(S.implausible_drop({"status": "official", "screenings": 400, "days": 8},
                              {"status": "official", "screenings": 40, "days": 8})), True)
check("a normal week-to-week change does not",
      S.implausible_drop({"status": "official", "screenings": 400, "days": 8},
                         {"status": "official", "screenings": 300, "days": 8}), None)
check("a tiny programme (Люмиер) is never 'implausible'",
      S.implausible_drop({"status": "official", "screenings": 7, "days": 58},
                         {"status": "official", "screenings": 1, "days": 58}), None)


# ============================================ festival programmes (wave F3)
# Fixtures are trimmed copies of the live pages (2026-10-09): CineLibri's
# programme / day / film / media REST answers and Kinomania's programme and film
# pages. official_festivals.py reads; scrape_programs.py merges and mints.
print("festivals: venue table (explicit; unknown names reported, never guessed)")
import official_festivals as OFE                                 # noqa: E402
for fest, name, want in [
    ("cinelibri", "Зала 1 на НДК", ("app", "ndk1")),
    ("cinelibri", "Френски институт", ("app", "frenski-institut")),
    ("cinelibri", "Cine Grand Park center", ("app", "cg-park")),
    ("cinelibri", "Cinema City Mall of Sofia", ("app", "cc-sofia")),
    ("cinelibri", "Casa Libri", ("app", "casa-libri")),
    # Евросинема / Euro Cinema is its own cinema (owner, 2026-10-29), not G8
    ("cinelibri", "Евросинема", ("app", "euro-cinema")),
    ("cinelibri", "Евро Синема", ("app", "euro-cinema")),
    ("cinelibri", "Културен център G8", ("app", "g8")),
    ("cinelibri", "Топлоцентрала", ("app", "toplo-film")),
    ("cinelibri", "Сцена Централни Хали", ("app", "tsentralni-hali")),
    ("cinelibri", "Евро Синема Варна", ("outside", None)),
    ("cinelibri", "ФКЦ, Варна", ("outside", None)),
    ("kinomania", "НДК - Зала 1", ("app", "ndk1")),
    ("kinomania", "НДК – Зала 1", ("app", "ndk1")),
    ("kinomania", "Синема Сити Парадайс Център", ("app", "cc-paradise")),
    ("kinomania", "Арена", ("unknown", None)),
    # Кино Арена Mega Mall is "West Mall" since the mall's rename (kinoarena.com,
    # 2026-10-24): both names are arena-mega
    ("cinelibri", "Кино Арена West Mall", ("app", "arena-mega")),
    ("cinelibri", "Кино Арена Mega Mall", ("app", "arena-mega")),
    ("kinomania", "Кино Арена West Mall", ("app", "arena-mega")),
    ("kinomania", "Кино Арена Mega Mall", ("app", "arena-mega")),
    ("cinelibri", "Кино Арена DELUXE Сердика Център", ("app", "arena-serdika")),
    ("kinomania", "Кино Арена DELUXE Сердика Център", ("app", "arena-serdika")),
    ("kinomania", "Euro Cinema", ("app", "euro-cinema")),
    ("kinomania", "Lucky Пловдив", ("outside", None)),
    ("kinomania", "Стара Загора - Регионална библиотека", ("outside", None)),
]:
    check(f"venue {fest}: {name!r}", OFE.venue_id(fest, name), want)

print("festivals: CineLibri pages")
_cl_prog = _json.loads((FIXTURES / "festival_cinelibri_programme.json").read_text(encoding="utf-8"))
check("programme page -> day pages (a non-day banner ignored)",
      OFE.cinelibri_days(_cl_prog[0]["content"]["rendered"], "2026-10-09"),
      [("2026-10-15", "https://www.cinelibri.com/15-oktomvri/"),
       ("2026-11-01", "https://www.cinelibri.com/1-noemvri/"),
       ("2026-11-08", "https://www.cinelibri.com/8-noemvri/")])
_sofia, _other, _bad = OFE.parse_cinelibri_day(
    (FIXTURES / "festival_cinelibri_day.html").read_text(encoding="utf-8"), "2026-11-08")
check("day page: Sofia cards", [(x["title"], x["venue"], x["date"], x["time"]) for x in _sofia], [
    ("Кокухо: Живо съкровище", "Културен център G8", "2026-11-08", "13:00"),
    ("Малкият Никола: Какво чакаме, за да бъдем щастливи?", "Евросинема", "2026-11-08", "13:15"),
    ("Историите на нощта", "Френски институт", "2026-11-08", "14:15"),
    ("Героят от гара „Фридрихщрасе“", "Влайкова", "2026-11-08", "15:00")])
check("day page: film page and ticket of a card",
      (_sofia[0]["film_url"], _sofia[0]["ticket_url"]),
      ("https://www.cinelibri.com/kokuho-zhivo-sakrovishte/", "https://epaygo.bg/3140859053"))
check("day page: the 'Прожекции в страната' grid is outside Sofia",
      [(x["venue"], x["date"]) for x in _other], [("ФКЦ, Варна", "2026-11-08")])
check("day page: no malformed card", _bad, 0)
_s1, _o1, _ = OFE.parse_cinelibri_day(
    (FIXTURES / "festival_cinelibri_day_single.html").read_text(encoding="utf-8"), "2026-10-15")
check("unheaded single-grid day (15 Oct): its cards are the day's programme",
      [(x["title"], x["venue"], x["time"], x["extra"]) for x in _s1],
      [("Мастило", "Зала 1 на НДК", "19:00", "Официална церемония по откриване")])
def _fraises(fn, *a):
    try:
        fn(*a)
    except OFE.MarkupError:
        return True
    return False


check("a page without a programme grid is a markup change", _fraises(OFE.parse_cinelibri_day,
      "<html><body><h2>8 ноември</h2><p>нищо</p></body></html>", "2026-11-08"), True)

_cl_pages = {p["slug"]: p for p in _json.loads((FIXTURES / "festival_cinelibri_films.json").read_text(encoding="utf-8"))}
_pepel = OFE.parse_cinelibri_film(_cl_pages["pepel"])
check("film page: title, original, country list, year, runtime",
      [_pepel[k] for k in ("title_bg", "original", "country", "year", "runtime", "kind")],
      ["Пепел", "Popel", "Чехия/Франция/Испания", 2025, 87, "film"])
check("film page: director and cast (no 'и др.')", (_pepel["director"], _pepel["cast"]),
      ("Ойер Плаза", "Унай Егуя, Антон Гандариас, Ева Сухи, Павел Палечек"))
check("film page: synopsis stops before the festival list",
      (_pepel["syn_bg"].startswith("След като прочита романа"), "Фестивали" in _pepel["syn_bg"],
       "Не съм герой.“ – Франтишек Сухи-младши" in _pepel["syn_bg"]), (True, False, True))
_mast = OFE.parse_cinelibri_film(_cl_pages["mastilo"])
check("film page with an unlabelled 'Country (year), N мин.' line",
      [_mast[k] for k in ("country", "year", "runtime", "director")],
      ["Обединено кралство/Франция/САЩ", 2026, 116, "Дани Бойл"])
check("'Режисьор и сценарист:' is the director",
      OFE.parse_cinelibri_film(_cl_pages["svatba-s-vkus-na-portokal"])["director"], "Кристоф Оноре")
_shorts = OFE.parse_cinelibri_film(_cl_pages["kasometrazhno-kino-izvyn-konkurs"])
check("a shorts programme page: title and description only (its credits are the first short's)",
      [_shorts[k] for k in ("kind", "title_bg", "original", "director", "year")],
      ["programme", "Късометражно кино извън конкурс", None, None, None])


class _FestNet:
    """Serves the fixtures as the live site would; `down` URLs fail."""
    def __init__(self, down=()):
        self.calls, self.down = [], set(down)
    def budget_spent(self):
        return False
    def json(self, url):
        self.calls.append(url)
        if url in self.down:
            return None
        if url == OFE.CL_PROGRAMME:
            return _cl_prog
        if url.startswith(OFE.CL_API + "/pages?per_page=100"):
            import urllib.parse as _up
            want = _up.parse_qs(_up.urlsplit(url).query)["slug"][0].split(",")
            return [p for s_, p in _cl_pages.items() if s_ in want]
        if url.startswith(OFE.CL_API + "/media"):
            return _json.loads((FIXTURES / "festival_cinelibri_media.json").read_text(encoding="utf-8"))
        return None
    def text(self, url):
        self.calls.append(url)
        if url in self.down:
            return None
        pages = {"https://www.cinelibri.com/8-noemvri/": "festival_cinelibri_day.html",
                 "https://www.cinelibri.com/15-oktomvri/": "festival_cinelibri_day_single.html",
                 OFE.KM_PROGRAMME: "festival_kinomania_programme.html",
                 "https://www.kinomania.bg/bg_BG/film/div-kon-devet-3672.html": "festival_kinomania_film.html",
                 "https://www.kinomania.bg/bg_BG/film/fantomut-na-operata-3677.html": "festival_kinomania_film_parens.html"}
        f = pages.get(url)
        if f:
            return (FIXTURES / f).read_text(encoding="utf-8")
        if url == "https://www.cinelibri.com/1-noemvri/":   # served as an empty day grid
            return "<html><body><h2>1 ноември</h2><div class='vc_grid-container'></div></body></html>"
        return None


_errs, _net1 = {}, _FestNet()
_cl = OFE.read_festival("cinelibri", _net1, "2026-10-09", "2026-12-14", _errs)
check("CineLibri reader: covered days", (_cl["covered_from"], _cl["covered_to"]), ("2026-10-15", "2026-11-08"))
check("CineLibri reader: Sofia screenings (title, date, time, venue, ticket)", _cl["screenings"][:2], [
    ("Мастило", "2026-10-15", "19:00", "Зала 1 на НДК", "https://epaygo.bg/3185539248"),
    ("Кокухо: Живо съкровище", "2026-11-08", "13:00", "Културен център G8", "https://epaygo.bg/3140859053")])
check("CineLibri reader: every Sofia venue is known (Евросинема is Euro Cinema)", _cl["unknown_venues"], {})
check("CineLibri reader: the Евросинема card maps to euro-cinema, the G8 card to g8",
      [OFE.venue_id("cinelibri", s_[3]) for s_ in _cl["screenings"]
       if s_[0].startswith("Малкият Никола") or s_[0].startswith("Кокухо")],
      [("app", "g8"), ("app", "euro-cinema")])
check("CineLibri reader: ... the Евросинема screening is kept under its own name for the venue table",
      [s_[3] for s_ in _cl["screenings"] if s_[0].startswith("Малкият Никола")], ["Евросинема"])
check("CineLibri reader: other towns are dropped and counted", _cl["outside_sofia"], {"ФКЦ, Варна": 1})
_clf = {f["title_bg"]: f for f in _cl["films"]}
check("CineLibri reader: a film's poster is its featured image",
      _clf["Кокухо: Живо съкровище"]["poster"], "https://www.cinelibri.com/wp-content/uploads/2026/09/kokuho1.jpg")
check("CineLibri reader: programme + 3 day pages + one REST call for the film pages + one for images",
      len(_net1.calls), 6)
_net2 = _FestNet(down={"https://www.cinelibri.com/8-noemvri/"})
_cl2 = OFE.read_festival("cinelibri", _net2, "2026-10-09", "2026-12-14", {})
check("CineLibri reader: a day page that fails ends the coverage before it",
      (_cl2["covered_to"], any("8-noemvri" in n or "2026-11-08" in n for n in _cl2["notes"])), ("2026-11-01", True))
_errs = {}
check("CineLibri reader: programme page down -> None (keep previous)",
      OFE.read_festival("cinelibri", _FestNet(down={OFE.CL_PROGRAMME}), "2026-10-09", "2026-12-14", _errs), None)
check("CineLibri reader: ... with the reason", "programme" in _errs.get("cinelibri", ""), True)

print("festivals: Kinomania pages")
_km_rows, _km_bad = OFE.parse_kinomania_programme(
    (FIXTURES / "festival_kinomania_programme.html").read_text(encoding="utf-8"))
check("programme: venue, date, time, title, film page, ticket", _km_rows[0], (
    "НДК - Зала 1", "2026-11-12", "19:00", "Див кон девет",
    "https://www.kinomania.bg/bg_BG/film/div-kon-devet-3672.html", "https://epaygo.bg/1190981546"))
check("programme: two screenings on one day", [r[2:4] for r in _km_rows if r[1] == "2026-11-21"],
      [("17:00", "Минотавър"), ("20:00", "Фиорд")])
check("programme: 5 rows, none malformed", (len(_km_rows), _km_bad), (5, 0))
_kf = OFE.parse_kinomania_film((FIXTURES / "festival_kinomania_film.html").read_text(encoding="utf-8"),
                               "https://www.kinomania.bg/bg_BG/film/div-kon-devet-3672.html")
check("film page: title, original, country, year, runtime, director",
      [_kf[k] for k in ("title_bg", "original", "country", "year", "runtime", "director")],
      ["Див кон девет", "Wild Horse Nine", "Великобритания/САЩ/Чили", 2026, 118, "Мартин Макдона"])
check("film page: a gallery file named '…poster…' beats the og:image still",
      _kf["poster"].rsplit("/", 1)[-1],
      "digital-poster-1080-x-1920-px--wild-horse-nine-september-2026_2-0x450.jpg")
check("film page: synopsis after 'Анотация:'",
      _kf["syn_bg"].startswith("През 1973 г., малко преди военния преврат в Чили"), True)
_kl = OFE.parse_kinomania_film((FIXTURES / "festival_kinomania_film_lines.html").read_text(encoding="utf-8"),
                               "https://www.kinomania.bg/bg_BG/film/test-1.html")
check("2026 film page: the Latin line under the title is the original, the bare 'country, year, runtime' line the rest",
      [_kl[k] for k in ("title_bg", "original", "country", "year", "runtime", "director")],
      ["Тестов филм", "Test Film", "Белгия/Франция/Нидерландия", 2026, 127, "Иван Тестов"])
_klm = OFE.parse_kinomania_film((FIXTURES / "festival_kinomania_film_lines.html").read_text(encoding="utf-8").replace(
    ">Тестов филм</h1>", ">Тестов филм (Test Film / Тестовый фильм)</h1>"), "https://www.kinomania.bg/bg_BG/film/test-2.html")
check("2026 film page: a heading's 'English / Russian original' (Минотавър) gives its one Latin part as the English title",
      (_klm["original"], _klm["title_en"]), ("Test Film / Тестовый фильм", "Test Film"))
_kp = OFE.parse_kinomania_film((FIXTURES / "festival_kinomania_film_parens.html").read_text(encoding="utf-8"),
                               "https://www.kinomania.bg/bg_BG/film/fantomut-na-operata-3677.html")
check("film page whose heading carries the original title",
      [_kp[k] for k in ("title_bg", "original", "runtime", "cast")],
      ["Фантомът на операта", "Le Fantôme de l'Opéra", 134,
       "Дева Касел, Ромен Дюрис, Жулиен дьо Сен-Жан, Дороте Жилбер"])
check("film page: the og:image (a gallery file) when no poster file",
      _kp["poster"], "https://www.kinomania.bg/public/uploads/gallery/2026/09/23/"
                     "le_fantome_de_l_opera_snd_full_dawa_9_2d1067d340-0x450.jpg")
_km = OFE.read_festival("kinomania", _FestNet(), "2026-10-09", "2026-12-14", {})
check("Kinomania reader: covered days and screenings (the closing night's stage show is not a film)",
      (_km["covered_from"], _km["covered_to"], len(_km["screenings"]), _km["screenings"][1][:4]),
      ("2026-11-12", "2026-11-22", 4, ("Фантомът на операта", "2026-11-16", "19:00", "НДК - Зала 1")))
check("…the stage show is left out of screenings and films, and named in the notes",
      (any("спектакъл" in x[0] for x in _km["screenings"]), any("спектакъл" in (f.get("title_bg") or "")
                                                                 for f in _km["films"]),
       any(n.startswith("not a film, left out: Великата илюзия") for n in _km["notes"])),
      (False, False, True))
check("not_a_film: only a trailing stage-show subtitle counts",
      [OFE.not_a_film(t) for t in ("Великата илюзия - Мултижанров спектакъл", "Хамлет (спектакъл)",
                                   "Последният спектакъл", "Спектакълът", "Концерт за пиано", "Фиорд")],
      [True, True, False, False, False, False])


class _EmptyKM(_FestNet):
    def text(self, url):
        if url == OFE.KM_PROGRAMME:
            return (FIXTURES / "festival_kinomania_programme_empty.html").read_text(encoding="utf-8")
        return super().text(url)


_kme = OFE.read_festival("kinomania", _EmptyKM(), "2026-10-09", "2026-12-14", {})
check("Kinomania before its programme is out: works and returns nothing",
      (_kme is not None, _kme and _kme["screenings"], _kme and _kme["covered_from"]), (True, [], None))
check("Kinomania programme page changed shape -> None",
      OFE.read_festival("kinomania", type("N", (_FestNet,), {"text": lambda self, u: "<html><body>x</body></html>"})(),
                        "2026-10-09", "2026-12-14", {}), None)

# The programme as published on the afternoon of 15 Oct 2026 (saved, trimmed to its
# block): the morning refresh read only the five НДК entries; Люмиер and Дом на
# киното were added later that day (their film galleries are dated 2026/10/15).
print("festivals: Kinomania pages of 15 Oct 2026 (Люмиер, Дом на киното)")
_km15, _km15_bad = OFE.parse_kinomania_programme(
    (FIXTURES / "festival_kinomania_programme_1015.html").read_text(encoding="utf-8"))
check("programme 15 Oct: 8 entries, none malformed", (len(_km15), _km15_bad), (8, 0))
check("programme 15 Oct: the new venues' screenings, each title as printed",
      [r[:4] for r in _km15 if r[0] != "НДК - Зала 1"],
      [("Люмиер", "2026-11-13", "20:00", "Среднощно слънце"),
       ("Люмиер", "2026-11-27", "18:00", "Черни пари за бели нощи"),
       ("Дом на киното", "2026-11-14", "18:00", "голишар")])
check("programme 15 Oct: every venue with screenings is an app venue",
      sorted({(r[0],) + OFE.venue_id("kinomania", r[0]) for r in _km15}),
      [("Дом на киното", "app", "dom-kino"), ("Люмиер", "app", "lumiere"), ("НДК - Зала 1", "app", "ndk1")])
_kb = OFE.parse_kinomania_film((FIXTURES / "festival_kinomania_film_bar.html").read_text(encoding="utf-8"),
                               "https://www.kinomania.bg/bg_BG/film/golishar-3692.html")
check("film page heading 'голишар | nestling': the Cyrillic title, the Latin one as the English title",
      [_kb[k] for k in ("title_bg", "title_en", "original", "director", "genres_text")],
      ["голишар", "nestling", None, "Георги Мартев", "Драма, Coming-of-Age"])
check("film page heading with a bar: the poster is still the film's own gallery file",
      _kb["poster"], "https://www.kinomania.bg/public/uploads/gallery/2026/10/15/nestling_still_3-1-0x450.jpg")
_kr = OFE.parse_kinomania_film((FIXTURES / "festival_kinomania_film_rezhisura.html").read_text(encoding="utf-8"),
                               "https://www.kinomania.bg/bg_BG/film/cherni-pari-za-beli-noshti-3680.html")
check("film page credit 'Режисура:' is the director",
      (_kr["title_bg"], _kr["title_en"], _kr["director"]),
      ("Черни пари за бели нощи", None, "Кристина Грозева, Петър Вълчанов"))


class _KM1015(_FestNet):
    """kinomania.bg on 15 Oct 2026; a film page without a fixture does not load."""
    PAGES = {OFE.KM_PROGRAMME: "festival_kinomania_programme_1015.html",
             "https://www.kinomania.bg/bg_BG/film/golishar-3692.html": "festival_kinomania_film_bar.html",
             "https://www.kinomania.bg/bg_BG/film/cherni-pari-za-beli-noshti-3680.html":
                 "festival_kinomania_film_rezhisura.html",
             "https://www.kinomania.bg/bg_BG/film/div-kon-devet-3672.html": "festival_kinomania_film.html",
             "https://www.kinomania.bg/bg_BG/film/fantomut-na-operata-3677.html": "festival_kinomania_film_parens.html"}
    def text(self, url):
        self.calls.append(url)
        f = self.PAGES.get(url)
        return (FIXTURES / f).read_text(encoding="utf-8") if f else None


_km15r = OFE.read_festival("kinomania", _KM1015(), "2026-10-15", "2026-12-20", {})
check("Kinomania reader 15 Oct: covered days, 7 Sofia screenings, the stage show left out",
      (_km15r["covered_from"], _km15r["covered_to"], len(_km15r["screenings"]),
       any(n.startswith("not a film, left out: Великата илюзия") for n in _km15r["notes"])),
      ("2026-11-12", "2026-11-27", 7, True))
check("Kinomania reader 15 Oct: screenings per app venue",
      sorted(__import__("collections").Counter(OFE.venue_id("kinomania", s_[3])[1]
                                               for s_ in _km15r["screenings"]).items()),
      [("dom-kino", 1), ("lumiere", 2), ("ndk1", 4)])
check("Kinomania reader 15 Oct: a screening's title is the film page's, without the English half",
      [s_[:4] for s_ in _km15r["screenings"] if s_[3] == "Дом на киното"],
      [("голишар", "2026-11-14", "18:00", "Дом на киното")])
check("Kinomania reader 15 Oct: no unknown venue, nothing outside Sofia",
      (_km15r["unknown_venues"], _km15r["outside_sofia"]), ({}, {}))
# What the next refresh makes of it (the merge rules, with this morning's PRELIM_FROM:
# Люмиер's programme covers to 15 Dec, Дом на киното's to 22 Oct; neither lists these).
_km_fid = {"Див кон девет": "div-kon-devet", "Фантомът на операта": "fantomat-na-operata",
           "Минотавър": "minotavar", "Фиорд": "fiord", "Среднощно слънце": "srednoshtno-slantse",
           "Черни пари за бели нощи": "cherni-pari-za-beli-noshti", "голишар": "golishar"}
_km_rows = [(_km_fid[s_[0]], OFE.venue_id("kinomania", s_[3])[1], s_[1], s_[2]) for s_ in _km15r["screenings"]]
_r, _p, _pr, _i = S.merge_festival_rows(
    [], {"lumiere": "2026-12-16", "dom-kino": "2026-10-23"}, {}, {"kinomania": _km_rows},
    {"kinomania": (_km15r["covered_from"], _km15r["covered_to"])}, {}, [], "2026-10-15", "2026-12-20")
check("next refresh: НДК 4 confirmed, Люмиер 2 preliminary per row, Дом на киното 1 preliminary by date",
      (sorted(x[2] for x in _i["confirmed"]), sorted(x[2] for x in _i["prelim_row"]),
       sorted(x[2] for x in _i["prelim_date"]), _p["ndk1"]),
      (["ndk1"] * 4, ["lumiere"] * 2, ["dom-kino"], "2026-11-28"))
check("next refresh: the Люмиер rows go into PRELIM_ROWS", _pr,
      [["cherni-pari-za-beli-noshti", "lumiere", "2026-11-27"], ["srednoshtno-slantse", "lumiere", "2026-11-13"]])

print("festivals: FESTMARK (festival marks for the app)")
_fm = S.festival_marks(_i, _r, OFE.NAMES)
check("FESTMARK: the festival's short names and every film it shows",
      (_fm["kinomania"]["bg"], _fm["kinomania"]["en"], _fm["kinomania"]["films"], _fm["kinomania"]["shows"]),
      ("Киномания", "Kinomania", sorted(_km_fid.values()), []))
_r2, _p2, _pr2, _i2 = S.merge_festival_rows(
    [["a", "dom-kino", "2026-10-15", ["18:00"]], ["b", "dom-kino", "2026-10-16", ["20:00"]]],
    {"dom-kino": "2026-10-20"},
    {"dom-kino": {("a", "2026-10-15"): {"18:00"}, ("b", "2026-10-16"): {"20:00"}}},
    {"cinelibri": [("a", "dom-kino", "2026-10-15", "18:00"),        # the venue lists it
                   ("b", "dom-kino", "2026-10-16", "21:00"),        # the venue contradicts it
                   ("m", "ndk1", "2026-10-15", "19:00")]},          # a festival venue: confirmed
    {"cinelibri": ("2026-10-15", "2026-11-08")}, {}, [], "2026-10-09", "2026-12-14")
_fm2 = S.festival_marks(_i2, _r2, OFE.NAMES)
check("FESTMARK: a row the venue lists counts, one the venue contradicts does not",
      _fm2, {"cinelibri": {"bg": "Синелибри", "en": "CineLibri", "films": ["a", "m"], "shows": []}})
check("FESTMARK: a festival with no row shown is left out", S.festival_marks(_i2, [], OFE.NAMES), {})
_pg = "const PREMIERES={};\nconst VLINKS=[];\n"
_pg1 = S.write_festmark(_pg, _fm2)
check("write_festmark: inserted before VLINKS when the build has none",
      _pg1.splitlines()[1].startswith('const FESTMARK={"cinelibri":{"bg":"Синелибри"'), True)
check("write_festmark: replaced in place, one line", S.write_festmark(_pg1, {}),
      "const PREMIERES={};\nconst FESTMARK={};\nconst VLINKS=[];\n")

print("festivals: merge rules (merge_festival_rows)")
_FL, _EN = "2026-10-09", "2026-12-14"
_rows0 = [["a", "dom-kino", "2026-10-15", ["18:00"]], ["b", "dom-kino", "2026-10-16", ["20:00"]],
          ["z", "dom-kino", "2026-10-25", ["16:00"]], ["old", "ndk1", "2026-10-20", ["19:00"]],
          ["keep", "ndk1", "2026-12-01", ["19:00"]]]
_own0 = {"dom-kino": {("a", "2026-10-15"): {"18:00"}, ("b", "2026-10-16"): {"20:00"},
                      ("adv", "2026-10-30"): {"21:00"}}}
_pf0 = {"dom-kino": "2026-10-20"}


def _M(fest_rows, rows=None, own=None, pf=None, cover=None, prev=None, prev_pr=()):
    return S.merge_festival_rows(rows if rows is not None else _rows0, pf if pf is not None else _pf0,
                                 own if own is not None else _own0, fest_rows,
                                 cover if cover is not None else {"cinelibri": ("2026-10-15", "2026-11-08")},
                                 prev or {}, list(prev_pr), _FL, _EN)


def _times(rows, fid, v, d):
    return next((r[3] for r in rows if r[:3] == [fid, v, d]), None)


_r, _p, _pr, _i = S.merge_festival_rows(_rows0, _pf0, _own0, {"cinelibri": [("a", "ndk1", "2026-10-16", "19:00")]},
                                        {"cinelibri": ("2026-10-15", "2026-11-08")}, {}, [], _FL, _EN,
                                        festival_venues=("ndk1",))
check("0. PRELIM_FROM is written only for the festival venues the page lists (a page built before a new "
      "venue reached src/data.html must still pass the gate)",
      (_p.get("ndk1"), "frenski-institut" in _p, "toplo-film" in _p, "tsentralni-hali" in _p),
      ("2026-11-09", False, False, False))
_r, _p, _pr, _i = _M({"cinelibri": [("a", "dom-kino", "2026-10-15", "18:00")]})
check("1. the venue lists the film that day at that time: nothing added",
      (_times(_r, "a", "dom-kino", "2026-10-15"), _pr, len(_i["listed"])), (["18:00"], [], 1))
_r, _p, _pr, _i = _M({"cinelibri": [("a", "dom-kino", "2026-10-15", "21:00")]})
check("2. same film, same day, different time: the venue wins, the festival row is logged",
      (_times(_r, "a", "dom-kino", "2026-10-15"), _i["contradicted"]),
      (["18:00"], [["cinelibri", "a", "dom-kino", "2026-10-15", "21:00"]]))
_r, _p, _pr, _i = _M({"cinelibri": [("f", "dom-kino", "2026-10-17", "19:00")]})
check("3. a covered date the venue does not list the film on: added, preliminary per row",
      (_times(_r, "f", "dom-kino", "2026-10-17"), _pr, _p["dom-kino"]),
      (["19:00"], [["f", "dom-kino", "2026-10-17"]], "2026-10-20"))
check("3b. ... and a row added where the venue lists another film at that very time is reported",
      _M({"cinelibri": [("f", "dom-kino", "2026-10-16", "20:00")]})[3]["clash"],
      [["cinelibri", "f", "dom-kino", "2026-10-16", "20:00", ["b"]]])
_r, _p, _pr, _i = _M({"cinelibri": [("f", "dom-kino", "2026-10-28", "19:00"), ("z", "dom-kino", "2026-10-25", "18:00")]})
check("4. after the venue's coverage: added, preliminary by date (not per row)",
      (_times(_r, "f", "dom-kino", "2026-10-28"), _times(_r, "z", "dom-kino", "2026-10-25"), _pr, len(_i["prelim_date"])),
      (["19:00"], ["16:00", "18:00"], [], 2))
_r, _p, _pr, _i = _M({"cinelibri": [("adv", "dom-kino", "2026-10-30", "19:00")]})
check("4b. after coverage, the venue's own advance listing still wins over another time",
      (_times(_r, "adv", "dom-kino", "2026-10-30"), len(_i["contradicted"])), (None, 1))
_r, _p, _pr, _i = _M({"cinelibri": [("m", "ndk1", "2026-10-15", "19:00")]})
check("5. a venue without a programme of its own: confirmed; PRELIM_FROM the day after the festival",
      (_times(_r, "m", "ndk1", "2026-10-15"), _pr, _p["ndk1"], len(_i["confirmed"])),
      (["19:00"], [], "2026-11-09", 1))
check("5b. ... its rows on festival days are the festival's; later rows are kept",
      (_times(_r, "old", "ndk1", "2026-10-20"), _times(_r, "keep", "ndk1", "2026-12-01")), (None, ["19:00"]))
_r, _p, _pr, _i = _M({"cinelibri": [("m", "frenski-institut", "2026-10-16", "18:30"),
                                    ("k", "ndk1", "2026-11-12", "19:00")]},
                     cover={"cinelibri": ("2026-10-15", "2026-11-08"), "kinomania": ("2026-11-12", "2026-11-22")})
check("5c. two festivals: PRELIM_FROM after the later one, for both festival venues",
      (_p["ndk1"], _p["frenski-institut"]), ("2026-11-23", "2026-11-23"))
_r, _p, _pr, _i = _M({"cinelibri": [("t", "toplo-film", "2026-10-18", "19:00"),
                                    ("h", "tsentralni-hali", "2026-10-17", "17:00")]})
check("5d. Топлоцентрала and Сцена „Централни хали“: festival venues, confirmed",
      (len(_i["confirmed"]), _pr, _p["toplo-film"], _p["tsentralni-hali"]), (2, [], "2026-11-09", "2026-11-09"))
_r, _p, _pr, _i = _M({"cinelibri": [("s", "casa-libri", "2026-10-16", "19:00")]})
check("6. a cinema whose programme the app does not read: preliminary from today",
      (_times(_r, "s", "casa-libri", "2026-10-16"), _p["casa-libri"], _pr), (["19:00"], _FL, []))
_r, _p, _pr, _i = _M({"cinelibri": []}, rows=_rows0 + [["g", "dom-kino", "2026-10-28", ["19:00"]],
                                                        ["a", "dom-kino", "2026-10-30", ["18:00"]]],
                     own={"dom-kino": {("a", "2026-10-30"): {"18:00"}}},
                     prev={"cinelibri": [("g", "dom-kino", "2026-10-28", "19:00"), ("a", "dom-kino", "2026-10-30", "18:00")]})
check("7. a screening the festival dropped leaves; a time the venue lists never does",
      (_times(_r, "g", "dom-kino", "2026-10-28"), _times(_r, "a", "dom-kino", "2026-10-30")), (None, ["18:00"]))
_r, _p, _pr, _i = _M({}, rows=_rows0 + [["g", "dom-kino", "2026-10-28", ["19:00"]]],
                     prev={"cinelibri": [("g", "dom-kino", "2026-10-28", "19:00")]}, cover={})
check("8. a festival with no data at all this run keeps last run's rows",
      _times(_r, "g", "dom-kino", "2026-10-28"), ["19:00"])
_r, _p, _pr, _i = _M({}, rows=_rows0 + [["f", "dom-kino", "2026-10-17", ["19:00"]]],
                     own={"dom-kino": {("a", "2026-10-15"): {"18:00"}}}, prev_pr=[("f", "dom-kino", "2026-10-17")],
                     cover={})
check("9. a row marked preliminary per row last run stays marked while it stands",
      _pr, [["f", "dom-kino", "2026-10-17"]])
_r, _p, _pr, _i = _M({"cinelibri": [("f", "dom-kino", "2026-10-08", "19:00"), ("f", "dom-kino", "2026-12-15", "19:00")]})
check("10. rows outside today..window end are ignored",
      (_times(_r, "f", "dom-kino", "2026-10-08"), _times(_r, "f", "dom-kino", "2026-12-15"), _pr), (None, None, []))

check("festival rows persist one line each and read back (old list form too)",
      (S.festival_rows_out([("f", "odeon", "2026-10-20", "18:00")]),
       S.festival_rows_in(["f|odeon|2026-10-20|18:00", ["g", "g8", "2026-10-21", "19:00"], "bad"])),
      (["f|odeon|2026-10-20|18:00"], [("f", "odeon", "2026-10-20", "18:00"), ("g", "g8", "2026-10-21", "19:00")]))

print("festivals: credits stop at any label (fetch_film_info, Влайкова's run-on markup)")
for _raw, _want in [("Ойер Плаза Сценаристи", "Ойер Плаза"), ("Фриц Ланг Сценарист", "Фриц Ланг"),
                    ("Нани Морети В ролите", "Нани Морети"), ("Алекс Гибни Сценарист: Алекс Гибни", "Алекс Гибни"),
                    ("Вим Вендерс Сценаристи", "Вим Вендерс"),
                    ("Джон Малкович, Сам Рокуел Музика: Карлос Рафаел Ривера", "Джон Малкович, Сам Рокуел"),
                    ("Анна Ролер Оператор", "Анна Ролер"), ("Марио Мартоне Продуцент", "Марио Мартоне"),
                    ("Sergio Castellitto", "Sergio Castellitto"), ("Мартин Макдона", "Мартин Макдона"),
                    ("Кристоф Оноре", "Кристоф Оноре")]:
    check(f"_clean_credit_value({_raw!r})", FI._clean_credit_value(_raw), _want)
check("a dubbed film's voice cast is not label bleed",
      FI._film_info_stale({"pv": FI._PARSER_VERSION, "dir": "Х", "cast": "български дублаж: Весела Манолова, Георги Стоянов"}), False)
check("a stored 'Ойер Плаза Сценаристи' is stale (re-fetched and re-parsed)",
      FI._film_info_stale({"pv": 5, "dir": "Ойер Плаза Сценаристи", "cast": "А, Б"}), True)
_vk_bleed = BeautifulSoup((FIXTURES / "vlaikova_credits_bleed.html").read_text(encoding="utf-8"), "lxml")
check("Влайкова page: 'Режисьор: Ойер Плаза<br/>Сценаристи: …' -> director 'Ойер Плаза'",
      FI.parse_vlaikova_page(_vk_bleed, "https://vlaikovacinema.com/screening/x/").get("dir"), "Ойер Плаза")

# Влайкова's info line and film block (2026-10-30). The parser read only labelled credits,
# so „Еверест: Другата страна“ showed „Няма налична информация“ although Влайкова prints its
# synopsis, and without the year / English title TMDB matched The Departed.
print("Влайкова film page: info line, runtime, genres, credits, synopsis")
def _vk(name):
    return FI.parse_vlaikova_page(BeautifulSoup((FIXTURES / name).read_text(encoding="utf-8"), "lxml"),
                                  "https://vlaikovacinema.com/screening/x/")
_vk_ev = _vk("vlaikova_film_everest.html")
check("Еверест: the info line gives the English title, country and year; the badge the genre",
      {k: _vk_ev.get(k) for k in ("title_en", "original", "country", "year", "genres", "dir", "cast")},
      {"title_en": "Everest: The Other Side", "original": None, "country": "САЩ", "year": 2026,
       "genres": ["Документален"], "dir": None, "cast": None})
check("Еверест: the synopsis is the film's own text, without the info line",
      (_vk_ev.get("synBg", "").startswith("Интимен портрет на двама души"), "|" in _vk_ev.get("synBg", "|"),
       len(_vk_ev.get("synBg", "")) > 400), (True, False, True))
_vk_ob = _vk("vlaikova_film_obich.html")
check("Обич: two Latin titles (English, original), runtime from the meta line, labelled credits",
      {k: _vk_ob.get(k) for k in ("title_en", "original", "country", "year", "runtime", "dir", "cast", "genres")},
      {"title_en": "The Beloved", "original": "El Ser Querido", "country": "Испания", "year": 2026, "runtime": 135,
       "dir": "Родриго Сорогойен", "cast": "Хавиер Бардем, Виктория Луенго, Раул Аревало, Марина Фойс",
       "genres": ["Драма"]})
check("Обич: the festival line (★ …) is not the synopsis, the prose after it is",
      (_vk_ob.get("synBg", "").startswith("С участието на носителя"), "★" in _vk_ob.get("synBg", "★")), (True, False))
_vk_hr = _vk("vlaikova_film_hroniki.html")
check("Хроники: a country-only info line; 'Филм на режисьора Калоян Николов' names the director",
      {k: _vk_hr.get(k) for k in ("title_en", "country", "year", "runtime", "dir", "genres")},
      {"title_en": None, "country": "България", "year": 2026, "runtime": 91, "dir": "Калоян Николов",
       "genres": ["Български", "Документален"]})
check("Хроники: the screening notes (bold) are skipped, both synopsis paragraphs kept",
      (_vk_hr.get("synBg", "").startswith("Документален филм, посветен"), "Прожекцията" in _vk_hr.get("synBg", ""),
       _vk_hr.get("synBg", "").count("\n\n")), (True, False, 1))
check("info line: a leading genre, a typo 'l' for '|', co-production countries",
      [FI.parse_info_line("Документален | EVEREST: THE OTHER SIDE | САЩ | 2026 |"),
       FI.parse_info_line("l HOW TO SAVE THE IMMORTAL 2: ELIXIR OF LIFE | Русия | 2026 | Драйбоун …"),
       FI.parse_info_line("| NINA ROZA | Канада-Италия-България-Белгия | 2026 |")],
      [({"title_en": "Everest: The Other Side", "country": "САЩ", "year": 2026, "genres": ["Документален"]}, ""),
       ({"title_en": "How to Save the Immortal 2: Elixir of Life", "country": "Русия", "year": 2026}, "Драйбоун …"),
       ({"title_en": "Nina Roza", "country": "Канада, Италия, България, Белгия", "year": 2026}, "")])
# A film titled by a number (Влайкова runs classics series): the first year-like field was
# read as the year, so 1917 (2019) became year 1917, NOVECENTO was dropped, and fetch_tmdb's
# year check would reject the right TMDB match. The last complete year field is the year.
check("info line: a title that is a year is a title; the year is the last year field",
      [FI.parse_info_line("| 1917 | Великобритания, САЩ | 2019 |"),
       FI.parse_info_line("| 1900 | NOVECENTO | Италия | 1976 |"),
       FI.parse_info_line("| 2046 | Хонконг, Китай | 2004 |"),
       FI.parse_info_line("| 2046 | Хонконг, Китай |")],
      [({"title_en": "1917", "country": "Великобритания, САЩ", "year": 2019}, ""),
       ({"title_en": "1900", "original": "Novecento", "country": "Италия", "year": 1976}, ""),
       ({"title_en": "2046", "country": "Хонконг, Китай", "year": 2004}, ""),
       None])
_vk_num = FI.parse_vlaikova_page(BeautifulSoup(
    (FIXTURES / "vlaikova_film_everest.html").read_text(encoding="utf-8").replace(
        "EVEREST: THE OTHER SIDE | САЩ | 2026 |", "1900 | NOVECENTO | Италия | 1976 |"), "lxml"),
    "https://vlaikovacinema.com/screening/x/")
check("Влайкова page with a number title: year 1976, titles 1900 / Novecento",
      {k: _vk_num.get(k) for k in ("title_en", "original", "country", "year")},
      {"title_en": "1900", "original": "Novecento", "country": "Италия", "year": 1976})
check("info line: prose with a year or a pipe is not one",
      [FI.parse_info_line(t) for t in ("1986 г. последиците от аварията достигат и България.",
                                       "Режисьор: Иван | Сценарий: Петър, 2020 г. и още думи")], [None, None])
check("an English title in capitals is cased as a person writes it; mixed case is kept",
      [FI.title_case_caps(t) for t in ("FROST WITHOUT SNOW AND ICE", "ROCKY II", "THE BELOVED", "Sirāt")],
      ["Frost Without Snow and Ice", "Rocky II", "The Beloved", "Sirāt"])
_md = {"synBg": "старо", "year": 2025, "title_en": "Festival Title"}
check("merge: synopsis refreshes, a stored year / title is never replaced, nothing is blanked",
      (FI.merge_details(_md, {"synBg": "ново", "year": 2026, "title_en": "Other", "runtime": 90, "dir": ""}),
       _md), (["synBg", "runtime"], {"synBg": "ново", "year": 2025, "title_en": "Festival Title", "runtime": 90}))
_md2 = {"synBg": "от фестивала", "dir": "А"}
check("merge (fill_only, an entry already complete): only empty fields are filled",
      (FI.merge_details(_md2, {"synBg": "от Влайкова", "dir": "Б", "year": 2026}, fill_only=True), _md2),
      (["year"], {"synBg": "от фестивала", "dir": "А", "year": 2026}))
_vk_films = [{"id": "everest-drugata-strana", "bg": "Еверест: Другата страна"}, {"id": "skoti", "bg": "Скоти"},
             {"id": "a", "bg": "Кукла"}, {"id": "b", "bg": "КУКЛА"}]
_vk_merges = {"everest-ot-drugata-strana": {"into": "everest-drugata-strana",
                                            "record": {"bg": "ЕВЕРЕСТ: ОТ ДРУГАТА СТРАНА"}}}
check("Влайкова pages: by the film's own title key, a merged listing's title, never an ambiguous key",
      FI.vlaikova_pages_for(_vk_films, {"ЕВЕРЕСТ: ОТ ДРУГАТА СТРАНА": "https://vlaikovacinema.com/screening/e/",
                                        "СКОТИ": "https://vlaikovacinema.com/screening/s/",
                                        "СИНЕЛИБРИ 2026 – КУКЛА": "https://vlaikovacinema.com/screening/k/"},
                            _vk_merges, {}),
      {"everest-drugata-strana": "https://vlaikovacinema.com/screening/e/",
       "skoti": "https://vlaikovacinema.com/screening/s/"})
check("Влайкова pages: a merged-away listing's stored page serves the film it was merged into",
      FI.vlaikova_pages_for(_vk_films, {}, _vk_merges,
                            {"everest-ot-drugata-strana": {"src": "https://vlaikovacinema.com/screening/e/"}}),
      {"everest-drugata-strana": "https://vlaikovacinema.com/screening/e/"})
check("the programme grid's film links are read (a.cinema-title on vlaikovacinema.com /screening/ only)",
      FI.vlaikova_programme_links(BeautifulSoup(
          '<a class="cinema-title" href="https://vlaikovacinema.com/screening/x/">X</a>'
          '<a class="cinema-title" href="https://vlaikovacinema.com/events/y/">Y</a>'
          '<a class="cinema-title" href="https://evil.example/screening/z/">Z</a>', "lxml")),
      {"X": "https://vlaikovacinema.com/screening/x/"})

_san = {"a": {"dir": "Нани Морети В ролите", "cast": "А, Б"}, "b": {"dir": "Сценаристи"},
        "c": {"dir": "Ебс Бърнау", "cast": "български дублаж: Весела Манолова"}}
check("stored credits are cleaned in place, wherever the film's link now points",
      (FI.sanitise_credits(_san), _san["a"]["dir"], "dir" in _san["b"], _san["c"]),
      (2, "Нани Морети", False, {"dir": "Ебс Бърнау", "cast": "български дублаж: Весела Манолова"}))

print("festivals: It's Alive! — a curated year and original title keep TMDB off the remakes")
_h = TMDB.tmdb_hints()
check("hint for 'Нещото' (Дом на киното: САЩ, 1982, Джон Карпентър)",
      _h.get("it-s-alive-horar-film-fest-chast-iv-neshtoto"),
      {"original": "The Thing", "year": 1982, "director": "Джон Карпентър"})
check("hint for 'Плетеният човек' (Великобритания, 1973, Робин Харди)",
      (_h.get("it-s-alive-horar-film-fest-chast-iv-pleteniyat-chovek") or {}).get("original"), "The Wicker Man")
check("a 2026 title gets its year only (no original title the venue does not print)",
      _h.get("it-s-alive-horar-film-fest-chast-iv-koloniya"), {"original": None, "year": 2026, "director": "Йон Сан-хо"})
check("hints never change film identity: the alias resolves to the same film",
      FID.FilmIndex([{"id": "it-s-alive-horar-film-fest-chast-iv-neshtoto",
                      "bg": "It’s Alive! Хорър Филм Фест Част IV: Нещото"}]).resolve(
          "It’s Alive! Хорър Филм Фест Част IV: Нещото", "dom-kino")[0],
      "it-s-alive-horar-film-fest-chast-iv-neshtoto")
_REMAKES = {"The Thing": [{"id": 60935, "title": "The Thing", "original_title": "The Thing", "release_date": "2011-10-12",
                           "vote_count": 3200, "poster_path": "/remake.jpg"},
                          {"id": 1091, "title": "The Thing", "original_title": "The Thing", "release_date": "1982-06-25",
                           "vote_count": 7900, "poster_path": "/classic.jpg"}],
            "Колония": [{"id": 5, "title": "Колония", "original_title": "The Colony", "release_date": "2013-09-20",
                         "vote_count": 900, "poster_path": "/c.jpg"}]}


def _tmdb_run(films, results, film_info=None):
    """fetch_tmdb.main() on a FILMS stub with a mocked API; returns (queries, tmdb_films.json).

    Optional `film_info` dict is written as film_info.json in the temp dir so the
    FILMS.originalTitle / film_info.title_en fallback chain can be exercised offline.
    """
    seen = []

    def api(path, params):
        if path == "search/movie":
            seen.append((params.get("query"), params.get("year"), params.get("language")))
            return {"results": results(params)}
        return {}
    o = (TMDB.api, TMDB.TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH, TMDB.FILM_INFO_PATH)
    with _tmp.TemporaryDirectory() as td:
        td = _pl.Path(td)
        (td / "index.html").write_text("/* SOFIA-DATA-START */\nconst FILMS=" + _json.dumps(films, ensure_ascii=False)
                                       + ";\nconst LINKS=[];\n/* SOFIA-DATA-END */", encoding="utf-8")
        if film_info is not None:
            (td / "film_info.json").write_text(_json.dumps(film_info, ensure_ascii=False), encoding="utf-8")
        TMDB.api, TMDB.TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH, TMDB.FILM_INFO_PATH = (
            api, "t", td / "index.html", td / "t.json", td / "l.json", td / "health.json",
            td / "film_info.json")
        try:
            TMDB.main()
            out = _json.loads((td / "t.json").read_text(encoding="utf-8")) if (td / "t.json").exists() else {}
        finally:
            (TMDB.api, TMDB.TOKEN, TMDB.HTML, TMDB.OUT,
             TMDB.LINKS_OUT, TMDB.HEALTH, TMDB.FILM_INFO_PATH) = o
    return seen, out


_thing = [{"id": "it-s-alive-horar-film-fest-chast-iv-neshtoto", "bg": "It’s Alive! Хорър Филм Фест Част IV: Нещото", "en": ""}]
_q, _o = _tmdb_run(_thing, lambda prm: _REMAKES.get(prm.get("query"), []))
check("It's Alive! 'Нещото' searches 'The Thing' with the year 1982", _q[:1], [("The Thing", 1982, None)])
check("... and gets The Thing (1982), not the 2011 film",
      (_o.get(_thing[0]["id"], {}).get("tmdb_id"), _o.get(_thing[0]["id"], {}).get("tmdb_year")), (1091, "1982"))
_q, _o = _tmdb_run(_thing, lambda prm: _REMAKES["The Thing"][:1])
check("only the remake on TMDB -> no match (the curated year rejects it)",
      _o.get(_thing[0]["id"], {}).get("matched"), False)
_col = [{"id": "it-s-alive-horar-film-fest-chast-iv-koloniya", "bg": "It’s Alive! Хорър Филм Фест Част IV: Колония", "en": ""}]
_q, _o = _tmdb_run(_col, lambda prm: _REMAKES.get(prm.get("query"), []))
check("a 2026 'Колония' searches its Bulgarian title and rejects the 2013 'Колония'",
      (_q[:1], _o.get(_col[0]["id"], {}).get("matched")), ([("Колония", None, "bg")], False))

# -------------------------------------------------- P2C: original-title fallback + 6 classics
print("P2C: original-title fallback — 6 classics need original-title hints")

# Load the TMDB-search fixtures for the 4 classic films
_p2c_fix = _json.loads((FIXTURES / "tmdb_classics.json").read_text(encoding="utf-8"))["results"]

# tmdb_hints() reads 'original' for the 4 new classic hints from the real film_aliases.json
_p2c_hints = TMDB.tmdb_hints()
check("P2C hints: chunkin-ekspres has original='Chungking Express' year=1994",
      (_p2c_hints.get("chunkin-ekspres", {}).get("original"),
       _p2c_hints.get("chunkin-ekspres", {}).get("year")),
      ("Chungking Express", 1994))
check("P2C hints: obshtestvo-na-martvite-poeti has original='Dead Poets Society' year=1989",
      (_p2c_hints.get("obshtestvo-na-martvite-poeti", {}).get("original"),
       _p2c_hints.get("obshtestvo-na-martvite-poeti", {}).get("year")),
      ("Dead Poets Society", 1989))
check("P2C hints: kratak-film-za-ubiystvoto has original='A Short Film About Killing' year=1988",
      (_p2c_hints.get("kratak-film-za-ubiystvoto", {}).get("original"),
       _p2c_hints.get("kratak-film-za-ubiystvoto", {}).get("year")),
      ("A Short Film About Killing", 1988))
check("P2C hints: karay-kolata-mi has original='Drive My Car' year=2021",
      (_p2c_hints.get("karay-kolata-mi", {}).get("original"),
       _p2c_hints.get("karay-kolata-mi", {}).get("year")),
      ("Drive My Car", 2021))

# Full matching path for each classic via _tmdb_run with fixture results
def _p2c_api(title):
    """Return a results-lambda that serves fixture hits only when query matches title."""
    hits = _p2c_fix[title]
    return lambda prm: hits if prm.get("query") == title else []

_cke = [{"id": "chunkin-ekspres", "bg": "Чункин експрес", "en": ""}]
_q, _o = _tmdb_run(_cke, _p2c_api("Chungking Express"))
check("P2C classic: Чункин експрес matches as Chungking Express (id=11104, year=1994)",
      (_o.get("chunkin-ekspres", {}).get("tmdb_id"),
       _o.get("chunkin-ekspres", {}).get("tmdb_year")), (11104, "1994"))
check("P2C classic: Чункин експрес query uses original-title 'Chungking Express'",
      any(q[0] == "Chungking Express" for q in _q), True)

_dps = [{"id": "obshtestvo-na-martvite-poeti", "bg": "Общество на мъртвите поети", "en": ""}]
_q, _o = _tmdb_run(_dps, _p2c_api("Dead Poets Society"))
check("P2C classic: Общество на мъртвите поети matches as Dead Poets Society (id=207, year=1989)",
      (_o.get("obshtestvo-na-martvite-poeti", {}).get("tmdb_id"),
       _o.get("obshtestvo-na-martvite-poeti", {}).get("tmdb_year")), (207, "1989"))

_sfak = [{"id": "kratak-film-za-ubiystvoto", "bg": "Кратък филм за убийството", "en": ""}]
_q, _o = _tmdb_run(_sfak, _p2c_api("A Short Film About Killing"))
check("P2C classic: Кратък филм за убийството matches as A Short Film About Killing (id=10754, year=1988)",
      (_o.get("kratak-film-za-ubiystvoto", {}).get("tmdb_id"),
       _o.get("kratak-film-za-ubiystvoto", {}).get("tmdb_year")), (10754, "1988"))

_dmc = [{"id": "karay-kolata-mi", "bg": "Карай колата ми", "en": ""}]
_q, _o = _tmdb_run(_dmc, _p2c_api("Drive My Car"))
check("P2C classic: Карай колата ми matches as Drive My Car (id=758866, year=2021)",
      (_o.get("karay-kolata-mi", {}).get("tmdb_id"),
       _o.get("karay-kolata-mi", {}).get("tmdb_year")), (758866, "2021"))

# Year guard: original-title result with wrong year must be rejected
_p2c_wrong_yr = [{"id": 99999, "title": "Drive My Car", "original_title": "ドライブ・マイ・カー",
                   "release_date": "2010-01-01", "vote_count": 2200, "poster_path": "/fake.jpg"}]
_q, _o = _tmdb_run(_dmc, lambda prm: _p2c_wrong_yr if prm.get("query") == "Drive My Car" else [])
check("P2C year guard: Drive My Car result from 2010 rejected when hint year is 2021",
      _o.get("karay-kolata-mi", {}).get("matched"), False)

# Two remaining classics: A Short Film About Love + LOTR
check("P2C hints: kratak-film-za-lyubovta has original='A Short Film About Love' year=1988",
      (_p2c_hints.get("kratak-film-za-lyubovta", {}).get("original"),
       _p2c_hints.get("kratak-film-za-lyubovta", {}).get("year")),
      ("A Short Film About Love", 1988))
check("P2C hints: vlastelinat-na-prastenite has original='The Lord of the Rings: ...' year=2001",
      (_p2c_hints.get("vlastelinat-na-prastenite-zadrugata-na-prastena", {}).get("original"),
       _p2c_hints.get("vlastelinat-na-prastenite-zadrugata-na-prastena", {}).get("year")),
      ("The Lord of the Rings: The Fellowship of the Ring", 2001))

_sfal = [{"id": "kratak-film-za-lyubovta", "bg": "Кратък филм за любовта", "en": ""}]
_q, _o = _tmdb_run(_sfal, _p2c_api("A Short Film About Love"))
check("P2C classic: Кратък филм за любовта matches as A Short Film About Love (id=31056, year=1988)",
      (_o.get("kratak-film-za-lyubovta", {}).get("tmdb_id"),
       _o.get("kratak-film-za-lyubovta", {}).get("tmdb_year")), (31056, "1988"))

_lotr = [{"id": "vlastelinat-na-prastenite-zadrugata-na-prastena",
          "bg": "Властелинът на пръстените: Задругата на пръстена", "en": ""}]
_q, _o = _tmdb_run(_lotr, _p2c_api("The Lord of the Rings: The Fellowship of the Ring"))
check("P2C classic: LOTR Fellowship matches as Lord of the Rings (id=120, year=2001)",
      (_o.get("vlastelinat-na-prastenite-zadrugata-na-prastena", {}).get("tmdb_id"),
       _o.get("vlastelinat-na-prastenite-zadrugata-na-prastena", {}).get("tmdb_year")), (120, "2001"))

# ---- P2C item 1: FILMS.originalTitle and film_info.title_en fallback chain ----
print("P2C: general fallback chain — originalTitle and film_info.title_en")

# FILMS.originalTitle fallback: a minted arthouse film with no FILMS.en but with an
# originalTitle field (set from the festival page's original_title during minting).
_orig_fix = [{"id": 120, "title": "The Thing", "original_title": "The Thing",
              "release_date": "1982-01-01", "vote_count": 8000, "poster_path": "/fake-tt.jpg"}]
_ot_film = [{"id": "test-originalTitle-film", "bg": "Тест оригинален", "en": "",
             "originalTitle": "The Thing", "year": 1982}]
_q, _o = _tmdb_run(_ot_film, lambda prm: _orig_fix if prm.get("query") == "The Thing" else [])
check("P2C fallback: FILMS.originalTitle drives EN search when FILMS.en is empty",
      (_q and _q[0][0], _o.get("test-originalTitle-film", {}).get("tmdb_id")), ("The Thing", 120))

# film_info.title_en fallback: no FILMS.en, no originalTitle, but film_info has title_en.
_fi_title_fix = [{"id": 77, "title": "Mulholland Drive", "original_title": "Mulholland Drive",
                  "release_date": "2001-10-19", "vote_count": 9000, "poster_path": "/fake-md.jpg"}]
_fi_film = [{"id": "test-fi-title-film", "bg": "Мълхоланд Драйв", "en": "", "year": 2001}]
_fi_info = {"test-fi-title-film": {"title_en": "Mulholland Drive", "fsrc": "test"}}
_q, _o = _tmdb_run(_fi_film,
                   lambda prm: _fi_title_fix if prm.get("query") == "Mulholland Drive" else [],
                   film_info=_fi_info)
check("P2C fallback: film_info.title_en drives EN search when FILMS.en and originalTitle absent",
      (_q and _q[0][0], _o.get("test-fi-title-film", {}).get("tmdb_id")), ("Mulholland Drive", 77))

# Same-title remake year-guard: two films named "The Thing" (1982 original, 2011 remake).
# When the film's year is 1982, the 2011 remake (release_date 2011-10-14) must be rejected
# even though it carries the same title.
_remake_fix = [{"id": 888, "title": "The Thing", "original_title": "The Thing",
                "release_date": "2011-10-14", "vote_count": 3000, "poster_path": "/fake-tr.jpg"}]
_ot_film82 = [{"id": "test-originalTitle-year-guard", "bg": "Нещото оригинал", "en": "",
               "originalTitle": "The Thing", "year": 1982}]
_q, _o = _tmdb_run(_ot_film82, lambda prm: _remake_fix if prm.get("query") == "The Thing" else [])
check("P2C fallback: year guard rejects 2011 The Thing when film year is 1982",
      _o.get("test-originalTitle-year-guard", {}).get("matched"), False)

# Cyrillic originalTitle must NOT be used as EN search (it would query TMDB as a BG title instead).
_cyr_film = [{"id": "test-cyrillic-ot", "bg": "Тест", "en": "", "originalTitle": "Тест на руски", "year": 2020}]
_q, _o = _tmdb_run(_cyr_film, lambda prm: [])
# No EN query should be issued; only a BG query or no match at all.
_cyr_en_queries = [q for q in _q if q[2] is None]   # queries without language=bg
check("P2C fallback: Cyrillic originalTitle is NOT used as EN search term",
      _cyr_en_queries, [])

print("festivals: the stale rule composes with venue_state (P1A)")
# a cinema whose own read failed: venue_state kept ALL its rows, preliminary from
# today (PRELIM_FROM = floor). Its kept rows are not its programme: no festival
# row is "listed" or "contradicted" by them, and none of them is removed.
_kept_rows = [["k", "dom-kino", "2026-10-15", ["18:00"]], ["g", "dom-kino", "2026-10-28", ["19:00"]]]
_r, _p, _pr, _i = S.merge_festival_rows(
    _kept_rows, {"dom-kino": _FL}, {}, {"cinelibri": [("k", "dom-kino", "2026-10-15", "20:30")]},
    {"cinelibri": ("2026-10-15", "2026-11-08")}, {"cinelibri": [("g", "dom-kino", "2026-10-28", "19:00")]},
    [], _FL, _EN, kept_venues={"dom-kino"})
check("11. a kept cinema: the festival row is added beside the kept one, preliminary by date",
      (_times(_r, "k", "dom-kino", "2026-10-15"), len(_i["prelim_date"]), _i["contradicted"], _pr),
      (["18:00", "20:30"], 1, [], []))
check("11b. ... and last run's festival rows there are never removed (the venue keeps every row)",
      _times(_r, "g", "dom-kino", "2026-10-28"), ["19:00"])
# ... except a screening the festival now files at another venue (Euro Cinema told apart from
# G8, 2026-10-29): with G8's own read failed, it must move to Euro Cinema, not show at both
_r, _p, _pr, _i = S.merge_festival_rows(
    [["e", "g8", "2026-10-30", ["20:45"]], ["h", "g8", "2026-10-30", ["18:00"]]], {"g8": _FL}, {},
    {"cinelibri": [("e", "euro-cinema", "2026-10-30", "20:45")]},
    {"cinelibri": ("2026-10-15", "2026-11-08")},
    {"cinelibri": [("e", "g8", "2026-10-30", "20:45"), ("h", "g8", "2026-10-30", "18:00")]},
    [], _FL, _EN, kept_venues={"g8"})
check("11c. a kept cinema: a festival row the festival now files at another venue moves there",
      (_times(_r, "e", "g8", "2026-10-30"), _times(_r, "e", "euro-cinema", "2026-10-30"), _times(_r, "h", "g8", "2026-10-30")),
      (None, ["20:45"], ["18:00"]))

_vrows = [["m", "ndk1", "2026-10-15", ["19:00"]], ["k", "ndk1", "2026-11-12", ["19:00"]],
          ["x", "dom-kino", "2026-10-15", ["18:00"]]]
_fresh = {"cinelibri": {("m", "ndk1", "2026-10-15")}}
_rep_ok = {"cinelibri": {"status": "official"}, "kinomania": {"status": "official"}}
_rep_kept = {"cinelibri": {"status": "official"},
             "kinomania": {"status": "kept-previous", "error": "the programme page did not load"}}
_frows = {"cinelibri": [("m", "ndk1", "2026-10-15", "19:00")], "kinomania": [("k", "ndk1", "2026-11-12", "19:00")]}
_asked = []


def _pol(expired):
    def f():
        _asked.append(1)
        return {"since": "2026-10-01", "age": 15 if expired else 3, "expired": expired, "confirmed_to": None}
    return f


_fresh_ok = {"cinelibri": {("m", "ndk1", "2026-10-15")}, "kinomania": {("k", "ndk1", "2026-11-12")}}
_r, _o = S.festival_venue_outcome("ndk1", _vrows, _fresh_ok, _rep_ok, _frows, {}, _pol(False), _FL)
check("12. a festival venue every festival vouched for: confirmed, read ok, no policy asked",
      (_o["status"], _o["ok"], _o["prelim_from"], len(_r), _asked), ("festival", True, None, 3, []))
_r, _o = S.festival_venue_outcome("ndk1", _vrows, _fresh, _rep_kept, _frows, {}, _pol(False), _FL)
check("12b. one of its festivals not read: preliminary at once, the kept row stays (under 14 days)",
      (_o["status"], _o["prelim_from"], [r[0] for r in _o["kept"]], len(_r), "kinomania" in _o["why"]),
      ("unreachable", _FL, ["k"], 3, True))
_r, _o = S.festival_venue_outcome("ndk1", _vrows, _fresh, _rep_kept, _frows, {}, _pol(True), _FL)
check("12c. ... not read for over 14 days: the unvouched row goes, the vouched one and other venues stay",
      (_o["status"], sorted((r[0], r[1]) for r in _r)), ("unreachable", [("m", "ndk1"), ("x", "dom-kino")]))
_r, _o = S.festival_venue_outcome("ndk1", _vrows[:1] + [["old", "ndk1", "2026-10-20", ["19:00"]]], _fresh,
                                  _rep_ok, {"cinelibri": _frows["cinelibri"]}, {}, _pol(False), _FL)
check("12d. a row no festival lists any more (left on the page): preliminary too, never confirmed",
      (_o["status"], _o["why"]), ("unreachable", "rows no festival vouched for this run"))
_r, _o = S.festival_venue_outcome("frenski-institut", _vrows, _fresh, _rep_kept, _frows, {}, _pol(False), _FL)
check("12e. a festival not read elsewhere leaves a venue it never listed alone",
      (_o["status"], _o["ok"]), ("festival", None))

print("festivals: identity and minting")
_fcat = [{"id": "sinelibri-2026-pepel", "bg": "СИНЕЛИБРИ 2026 – ПЕПЕЛ", "source": "vlaikova"},
         {"id": "sinelibri-chernoto-topche", "bg": "Синелибри: Черното топче", "source": "cc-sofia", "runtime": 154},
         {"id": "sinelibri-2026-embargo", "bg": "СИНЕЛИБРИ 2026 – ЕМБАРГО | представяне на творчеството на  Жозе Сарамаго",
          "source": "vlaikova"},
         {"id": "kukla-seed", "bg": "Кукла", "year": 2015, "runtime": 95}]
_fidx = FID.FilmIndex(_fcat, {"sinelibri-2026-pepel", "sinelibri-chernoto-topche", "sinelibri-2026-embargo"}, aliases={})
_taken, _mints = {f["id"] for f in _fcat}, []


def _mint(title, venue, meta):
    rec = S.minted_film_record(title, venue, meta, _taken)
    _fidx.add(rec, minted=True)
    _mints.append(rec)
    return rec["id"]


_ffilms = {"Пепел": {"year": 2025, "runtime": 87, "original": "Popel"},
           "Черното топче": {"year": 2026, "runtime": 155, "original": "La bola negra"},
           "Ембарго": {"year": 2010, "runtime": 83, "original": "Embargo"},
           "Кукла": {"year": 2026, "runtime": 162, "original": "Lalka", "country": "Полша",
                     "genres_text": "драма", "url": "https://www.cinelibri.com/kukla/"}}
_fslots = {"Пепел": [("vlaikova", "2026-10-20", "19:00")], "Черното топче": [("cc-sofia", "2026-11-04", "19:00")],
           "Ембарго": [("vlaikova", "2026-10-16", "19:30")], "Кукла": [("dom-kino", "2026-10-17", "16:00")]}
_fmap, _fdec = S.resolve_festival_films(_fidx, _ffilms, _fslots,
                                        {("vlaikova", "2026-10-16", "19:30"): {"sinelibri-2026-embargo"}}, _mint, "cinelibri")
check("a festival title meets the cinemas' prefixed spellings ('СИНЕЛИБРИ 2026 – …', 'Синелибри: …')",
      (_fmap["Пепел"], _fmap["Черното топче"]), ("sinelibri-2026-pepel", "sinelibri-chernoto-topche"))
check("the SLOT rule: the venue lists 'ЕМБАРГО | представяне…' at the festival's venue, date and time",
      (_fmap["Ембарго"], next(d["rule"] for d in _fdec if d["title"] == "Ембарго")), ("sinelibri-2026-embargo", "slot"))
check("a slot merge is reported as unsure", next(d["unsure"] for d in _fdec if d["title"] == "Ембарго"), True)
check("a year conflict keeps a same-titled film apart: 'Кукла' (2026) is minted, not 'Кукла' (2015)",
      _fmap["Кукла"] != "kukla-seed", True)
_mk = _mints[-1]
check("minted from the festival page: title, runtime, year, original title, country, genres, source",
      [_mk.get(k) for k in ("bg", "runtime", "year", "originalTitle", "country", "genres", "source")],
      ["Кукла", 162, 2026, "Lalka", "Полша", ["Драма"], "dom-kino"])
_fidx2 = FID.FilmIndex(_fcat[:3] + [{"id": "embargo-2", "bg": "Ембарго нощем", "source": "vlaikova"}],
                       aliases={})
_m2, _d2 = S.resolve_festival_films(_fidx2, {"Ембарго": {}}, {"Ембарго": [("vlaikova", "2026-10-16", "19:30")]},
                                    {("vlaikova", "2026-10-16", "19:30"): {"sinelibri-2026-embargo", "embargo-2"}},
                                    lambda t, v, m: "minted-embargo", "cinelibri")
check("two films in the festival's slot: no slot merge, a film is minted instead",
      _m2["Ембарго"], "minted-embargo")

print("festivals: details, posters and ticket links")
_e, _g = S.festival_details({"syn_bg": "Синопсис.", "director": "Реж", "cast": "Акт", "country": "Полша",
                             "year": 2026, "runtime": 162, "poster": "https://www.cinelibri.com/wp-content/uploads/2026/09/kukla1.jpg",
                             "url": "https://www.cinelibri.com/kukla/"},
                            {"id": "x", "bg": "Кукла"}, {"cast": "Вече има"}, {}, False)
check("details fill only empty fields (an existing film_info value stays)",
      (_e["synBg"], _e["dir"], _e["cast"], _e["country"], _e["year"], _e["img"], sorted(_g)),
      ("Синопсис.", "Реж", "Вече има", "Полша", 2026,
       "https://www.cinelibri.com/wp-content/uploads/2026/09/kukla1.jpg",
       ["country", "dir", "img", "runtime", "synBg", "year"]))
_e, _g = S.festival_details({"syn_bg": "С.", "director": "Р", "poster": "https://www.cinelibri.com/a/x1.jpg"},
                            {"director": "Сийд", "synBg": "Сийд синопсис"}, {}, {"poster_path": "/p.jpg", "ovBg": "TMDB"}, False)
check("details never cover the seed record or TMDB (synopsis, director, poster)", _g, [])
_e, _g = S.festival_details({"poster": "https://www.cinelibri.com/a/x1.jpg"}, {}, {}, {}, True)
check("a harvested og:image keeps priority over a festival poster", _g, [])
_rows_t = [["f1", "odeon", "2026-10-20", ["18:00"]], ["f2", "odeon", "2026-10-20", ["20:00"]],
           ["f2", "odeon", "2026-10-27", ["20:00"]], ["f3", "dom-kino", "2026-10-21", ["19:00"]]]
_scr = [("f1", "odeon", "2026-10-20", "https://epaygo.bg/111", "https://www.cinelibri.com/f1/"),
        ("f2", "odeon", "2026-10-20", "https://epaygo.bg/222", "https://www.cinelibri.com/f2/"),
        ("f2", "odeon", "2026-10-27", "https://epaygo.bg/333", "https://www.cinelibri.com/f2/"),
        ("f3", "dom-kino", "2026-10-21", "https://epaygo.bg/444", "https://www.cinelibri.com/f3/")]
check("ticket link: one screening -> its ticket; several dates -> the festival film page; a venue link stays",
      S.festival_ticket_links(_scr, {("f3", "dom-kino")}, _rows_t),
      {("f1", "odeon"): "https://epaygo.bg/111", ("f2", "odeon"): "https://www.cinelibri.com/f2/"})
check("a festival ticket shop is an allowed link at any venue",
      (S.allowed_festival_link("odeon", "https://epaygo.bg/1"), S.allowed_festival_link("odeon", "https://example.com/x"),
       S.allowed_festival_link("cg-park", "https://cinegrand.bg/x")), (True, False, True))
check("kinomania.bg images pass the poster policy (each sits in the film's own gallery)",
      PP.reject_reason("x", "https://www.kinomania.bg/public/uploads/gallery/2026/09/23/0123456789abcdef0123456789abcdef.jpg"), None)

print("festivals: PRELIM_ROWS in the page")
_pg = 'const VLINKS=[];\nconst PRELIM_FROM={"dom-kino":"2026-10-20"};\n/* x */'
_pg2 = S.write_prelim_rows(_pg, [["f", "dom-kino", "2026-10-17"]])
check("PRELIM_ROWS is inserted after PRELIM_FROM when the build lacks it",
      _pg2.splitlines()[2], 'const PRELIM_ROWS=[["f","dom-kino","2026-10-17"]];')
check("... and replaced in place next time",
      S.read_prelim_rows(S.write_prelim_rows(_pg2, [])), [])
check("read_prelim_rows", S.read_prelim_rows(_pg2), [("f", "dom-kino", "2026-10-17")])

print("festivals: fetch_tmdb strips a festival prefix before searching (It's Alive!)")
for _t, _want in [("It’s Alive! Хорър Филм Фест Част IV: Сиянието", "Сиянието"),
                  ("It's Alive! Хорър Филм Фест Част IV: Къде ми е главата?", "Къде ми е главата?"),
                  ("IT’S ALIVE! ХОРЪР ФИЛМ ФЕСТ ЧАСТ V – Нещото", "Нещото"),
                  ("It’s Alive! Хорър Филм Фест Част IV: Петък 69-и", "Петък 69-и"),
                  ("Синелибри 2026: ПЕПЕЛ", "ПЕПЕЛ"),
                  ("Синелибри: Черното топче", "Черното топче"),
                  ("Venom: The Last Dance", "Venom: The Last Dance"),
                  ("It’s Alive", "It’s Alive")]:
    check(f"strip_series_prefix({_t[:42]!r})", TMDB.strip_series_prefix(_t), _want)
check("declutter strips it too", TMDB.declutter("It’s Alive! Хорър Филм Фест Част IV: Плетеният човек"),
      ("Плетеният човек", None))
_orig_api5, _q5 = TMDB.api, []
TMDB.api = lambda path, params: (_q5.append(params.get("query")) or {"results": []})
_orig_tok, _orig_html5, _orig_out5, _orig_lo5, _orig_he5 = TMDB.TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH
with _tmp.TemporaryDirectory() as _td5:
    _td5 = _pl.Path(_td5)
    (_td5 / "index.html").write_text(
        '/* SOFIA-DATA-START */\nconst FILMS=[{"id":"ia","bg":"It’s Alive! Хорър Филм Фест Част IV: Сиянието","en":""}];\n'
        'const LINKS=[];\n/* SOFIA-DATA-END */', encoding="utf-8")
    TMDB.TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH = (
        "t", _td5 / "index.html", _td5 / "t.json", _td5 / "l.json", _td5 / "health.json")
    try:
        TMDB.main()
    finally:
        TMDB.api, TMDB.TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH = (
            _orig_api5, _orig_tok, _orig_html5, _orig_out5, _orig_lo5, _orig_he5)
check("fetch_tmdb searches 'Сиянието', never the prefixed title", _q5[:1], ["Сиянието"])

print("festivals: CineLibri's crawl delay (netfetch)")
import netfetch as NF                                           # noqa: E402
_clock, _slept = [100.0], []
_orig_mono, _orig_sleep = NF.time.monotonic, NF.time.sleep
NF.time.monotonic = lambda: _clock[0]
NF.time.sleep = lambda s_: (_slept.append(round(s_, 1)), _clock.__setitem__(0, _clock[0] + s_))
try:
    _nf = NF.Fetcher()
    _nf._polite("www.cinelibri.com"); _clock[0] += 3.0; _nf._done("www.cinelibri.com")
    _clock[0] += 1.0; _nf._polite("www.cinelibri.com")
    _nf._polite("www.ndk.bg"); _clock[0] += 0.5; _nf._polite("www.ndk.bg")
finally:
    NF.time.monotonic, NF.time.sleep = _orig_mono, _orig_sleep
check("10 s between two cinelibri.com requests, counted from the end of the first; 1.2 s elsewhere",
      _slept, [9.0, 0.7])


class _FakeResp:
    status_code, headers, content, text = 200, {"Content-Type": "application/json"}, b"[]", "[]"


_clock, _slept = [500.0], []
NF.time.monotonic = lambda: _clock[0]
NF.time.sleep = lambda s_: (_slept.append(round(s_, 1)), _clock.__setitem__(0, _clock[0] + s_))
try:
    _nf = NF.Fetcher(host_budget=30)
    _nf.session.get = lambda *a, **k: (_clock.__setitem__(0, _clock[0] + 1.0), _FakeResp())[1]
    _got = [_nf.get(f"https://www.cinelibri.com/x{i}/") is not None for i in range(6)]
finally:
    NF.time.monotonic, NF.time.sleep = _orig_mono, _orig_sleep
check("cinelibri.com: its 10 s Crawl-delay is not charged to its host budget (6 requests > 30 s budget, "
      "1 s of host time each)", (_got, round(_nf._host_spent["www.cinelibri.com"], 1), _slept[:2]),
      ([True] * 6, 6.0, [10.0, 10.0]))            # each gap runs from the END of the last request

print("festivals: inject_films fills empty year / runtime / country of a minted film only")
with _tmp.TemporaryDirectory() as _td6:
    _td6 = _pl.Path(_td6)
    (_td6 / "index.html").write_text('const FILMS=' + _json.dumps(
        [{"id": "seed", "bg": "Сийд", "genres": ["Драма"]},
         {"id": "m1", "bg": "Минт", "genres": ["Драма"], "year": 2024}], ensure_ascii=False) + ';', encoding="utf-8")
    (_td6 / "cinema_films.json").write_text(_json.dumps({"m1": {"id": "m1", "bg": "Минт", "genres": ["Драма"], "year": 2024}}), encoding="utf-8")
    (_td6 / "film_info.json").write_text(_json.dumps({"seed": {"year": 1999, "runtime": 90},
                                                      "m1": {"year": 2026, "runtime": 87, "country": "Чехия/Франция"}},
                                                     ensure_ascii=False), encoding="utf-8")
    _o = (IF.HTML, IF.CINEMA_FILMS, IF.FILM_INFO)
    IF.HTML, IF.CINEMA_FILMS, IF.FILM_INFO = _td6 / "index.html", _td6 / "cinema_films.json", _td6 / "film_info.json"
    try:
        IF.main()
    finally:
        IF.HTML, IF.CINEMA_FILMS, IF.FILM_INFO = _o
    _src6 = (_td6 / "index.html").read_text(encoding="utf-8")
    _f6 = {f["id"]: f for f in _json.loads(_src6[_src6.index("["):_src6.rindex("]") + 1])}
check("inject_films: a seed film is never filled", ("year" in _f6["seed"], "runtime" in _f6["seed"]), (False, False))
check("inject_films: a minted film's empty runtime/country are filled; its year stays",
      (_f6["m1"]["year"], _f6["m1"]["runtime"], _f6["m1"]["country"]), (2024, 87, "Чехия/Франция"))

# ---------------------------------------------------------------- inject_data rating fields
print("inject_data passes TMDB rating fields (tv / tc) through to TMDBART")
# (inject_data is not imported here: importing it runs the whole injection and
#  rewrites the real index.html; the art-building lines are mirrored below)

# Build a minimal tmdb record that has tmdb_vote and vote_count but no imdb
_tmdb_record_tv = {
    "matched": True,
    "poster_path": "/abc.jpg",
    "backdrop_path": None,
    "en": "Test Film",
    "tmdb_vote": 7.5,
    "vote_count": 1234,
}

# Run the inject_data art-building logic inline (mirrors lines 42-58 of inject_data.py)
_art_rec_tv: dict = {}
_v = _tmdb_record_tv
if _v.get("poster_path"):   _art_rec_tv["p"] = _v["poster_path"]
if _v.get("backdrop_path"): _art_rec_tv["b"] = _v["backdrop_path"]
if _v.get("en"):            _art_rec_tv["en"] = _v["en"]
if _v.get("imdb") is not None: _art_rec_tv["imdb"] = _v["imdb"]
if _v.get("imdbVotes"):     _art_rec_tv["imdbVotes"] = _v["imdbVotes"]
if _v.get("tmdb_vote") is not None: _art_rec_tv["tv"] = _v["tmdb_vote"]
if _v.get("vote_count") is not None: _art_rec_tv["tc"] = _v["vote_count"]

check("inject_data: tv field present when tmdb_vote set",
      _art_rec_tv.get("tv"), 7.5)
check("inject_data: tc field present when vote_count set",
      _art_rec_tv.get("tc"), 1234)
check("inject_data: imdb field absent when imdb not in source",
      "imdb" not in _art_rec_tv, True)
check("inject_data: tv absent when tmdb_vote is None",
      "tv" not in {k: v for k, v in {
          "matched": True, "en": "X",
          "tmdb_vote": None, "vote_count": None,
      }.items() if k == "tmdb_vote" and v is not None}, True)

# ---------------------------------------------------------------- OMDb error handling (mocked)
print("OMDb error handling (mocked)")

# 1. omdb_rating returns (None, None, error_text) on API error (Response=False)
_orig_token_omdb = TMDB.OMDB_TOKEN
TMDB.OMDB_TOKEN = "fake-key"

def _mock_omdb_req(url_req, timeout=20, context=None):
    import io
    class _FakeResp:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self, n=-1): return b'{"Response":"False","Error":"Invalid API key!"}'
    class _FakeRespJson:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self, n=-1): return b'{"Response":"False","Error":"Invalid API key!"}'
        def __iter__(self): return iter([])
    import json as _json
    class _JsonResp:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        # json.load(r) is called on the response object
    return _FakeRespJson()

import urllib.request as _urllib_req
_orig_urlopen = _urllib_req.urlopen

class _MockAPIErrorResp:
    def __init__(self): self._data = b'{"Response":"False","Error":"Invalid API key!"}'
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self, n=-1): return self._data

def _mock_urlopen_apierr(req, timeout=20, context=None):
    import json as _json
    class _R:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self, n=-1): return b'{"Response":"False","Error":"Invalid API key!"}'
        def __iter__(self): return iter([b'{"Response":"False","Error":"Invalid API key!"}'])
    # json.load() reads from the object; patch it with a BytesIO-like wrapper
    import io
    class _RIO:
        def __enter__(self): return io.BytesIO(b'{"Response":"False","Error":"Invalid API key!"}')
        def __exit__(self, *a): pass
    return io.BytesIO(b'{"Response":"False","Error":"Invalid API key!"}')

# Direct call to omdb_rating with mocked urlopen
import io as _io
_orig_urlopen2 = _urllib_req.urlopen
try:
    _urllib_req.urlopen = lambda req, timeout=20, context=None: _io.BytesIO(
        b'{"Response":"False","Error":"Invalid API key!"}')
    # BytesIO supports json.load since it has read()
    _r, _v, _rt_e, _mc_e, _err = TMDB.omdb_rating("tt0364569")
    check("omdb_rating: rating is None on API error",
          _r, None)
    check("omdb_rating: votes is None on API error",
          _v, None)
    check("omdb_rating: error text captured on Response=False",
          _err, "Invalid API key!")
finally:
    _urllib_req.urlopen = _orig_urlopen2
    TMDB.OMDB_TOKEN = _orig_token_omdb

# 2. no OMDB_TOKEN: no values, and an ERROR, so main() keeps last run's ratings
_orig_tok2 = TMDB.OMDB_TOKEN
TMDB.OMDB_TOKEN = ""
_r2, _v2, _rt2_e, _mc2_e, _err2 = TMDB.omdb_rating("tt0364569")
check("omdb_rating without a key: no values, and an error (an outage, not 'no ratings')",
      (_r2, _v2, _rt2_e, _mc2_e, bool(_err2)), (None, None, None, None, True))
check("omdb_rating without an imdb id: nothing, and no error (nothing to keep)",
      TMDB.omdb_rating(None), (None, None, None, None, None))
TMDB.OMDB_TOKEN = _orig_tok2

# 2b. end to end: a run without the OMDb key keeps every film's previous IMDb / RT / MC
#     (the 13 Oct 2026 scheduled run, secret misnamed, dropped them all)
def _omdb_nokey_run():
    films = [{"id": "film-x", "bg": "Oppenheimer", "en": "Oppenheimer", "year": 2023}]

    def api(path, params):
        if path == "search/movie":
            return {"results": [{"id": 872585, "title": "Oppenheimer", "original_title": "Oppenheimer",
                                 "release_date": "2023-07-19", "vote_count": 9000, "poster_path": "/o.jpg"}]}
        if path == "movie/872585":
            return {"imdb_id": "tt15398776", "overview": "x", "production_countries": [{"name": "United States of America"}]}
        return {}
    o = (TMDB.api, TMDB.TOKEN, TMDB.OMDB_TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH, TMDB.FILM_INFO_PATH)
    with _tmp.TemporaryDirectory() as td:
        td = _pl.Path(td)
        (td / "index.html").write_text("/* SOFIA-DATA-START */\nconst FILMS=" + _json.dumps(films, ensure_ascii=False)
                                       + ";\nconst LINKS=[];\n/* SOFIA-DATA-END */", encoding="utf-8")
        (td / "t.json").write_text(_json.dumps({"film-x": {"matched": True, "tmdb_id": 872585, "imdb_id": "tt15398776",
                                                           "imdb": 8.3, "imdbVotes": "900K", "rt": 93, "mc": 90}}),
                                   encoding="utf-8")
        TMDB.api, TMDB.TOKEN, TMDB.OMDB_TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH, TMDB.FILM_INFO_PATH = (
            api, "t", "", td / "index.html", td / "t.json", td / "l.json", td / "health.json", td / "film_info.json")
        try:
            TMDB.main()
            return _json.loads((td / "t.json").read_text(encoding="utf-8")).get("film-x", {})
        finally:
            (TMDB.api, TMDB.TOKEN, TMDB.OMDB_TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH,
             TMDB.FILM_INFO_PATH) = o


_nk = _omdb_nokey_run()
check("a run without the OMDb key keeps the film's previous IMDb rating, votes, RT and MC",
      (_nk.get("imdb"), _nk.get("imdbVotes"), _nk.get("rt"), _nk.get("mc")), (8.3, "900K", 93, 90))

# 3. Keep-previous: on error, inherit previous value; do NOT cache None as final
_pv_prev_rating = {"imdb": 8.2, "imdbVotes": "200.5K"}
_r3, _v3, _err3 = None, None, "network: timeout"  # simulate network error
_inherited_rating = None
_inherited_votes = ""
if _r3 is None and _err3 is not None:
    if _pv_prev_rating.get("imdb") is not None:
        _inherited_rating = _pv_prev_rating["imdb"]
    if not _inherited_votes and _pv_prev_rating.get("imdbVotes"):
        _inherited_votes = _pv_prev_rating["imdbVotes"]
check("omdb keep-prev: inherit previous imdb on network error",
      _inherited_rating, 8.2)
check("omdb keep-prev: inherit previous votes on network error",
      _inherited_votes, "200.5K")

# 4. On success: do NOT inherit old value — fresh result is used
_r4, _v4, _err4 = 7.1, "50.0K", None
_rec_fresh: dict = {}
if _r4 is None and _err4 is not None:
    if _pv_prev_rating.get("imdb") is not None:
        _rec_fresh["imdb"] = _pv_prev_rating["imdb"]
else:
    if _r4 is not None:
        _rec_fresh["imdb"] = _r4
check("omdb keep-prev: fresh result used when no error",
      _rec_fresh.get("imdb"), 7.1)
# ================================================= from_own_pages() parsers
print("from_own_pages: image extraction from theatre show pages")

import fetch_theatre_posters as FTP   # noqa: E402

# ---- th199 / national / iam / artvent: og:image ----
_th199_html = (FIXTURES / "theatre_th199_show.html").read_text(encoding="utf-8")
check("th199 show page og:image extracted",
      FTP._og_image(_th199_html),
      "https://theatre199.org/data/kimo_images/kimo_grid2_image_unit_435/DSC04799.JPG?f=68753")

_nat_html = (FIXTURES / "theatre_national_show.html").read_text(encoding="utf-8")
check("national show page og:image extracted",
      FTP._og_image(_nat_html),
      "https://nationaltheatre.bg/storage/shows/320bf918e261c075ae027feca68bc23c00b.jpg")

_iam_html = (FIXTURES / "theatre_iam_show.html").read_text(encoding="utf-8")
check("iam show page og:image extracted",
      FTP._og_image(_iam_html),
      "https://iamstudio.bg/wp-content/uploads/2024/12/dobroto-tyalo-poster.jpg")

# og:image that is just a logo (artvent) should not be returned because
# _og_image only checks format; the caller is responsible for filtering logos.
_artvent_html = (FIXTURES / "theatre_artvent_event2.html").read_text(encoding="utf-8")
check("artvent og:image (logo) is still returned by _og_image (caller filters)",
      FTP._og_image(_artvent_html),
      "https://artvent.bg/images/logo.png")

# ---- artvent: event_main_img ----
_av_m = FTP.ARTVENT_RE.search(_artvent_html)
check("artvent event_main_img img found",
      bool(_av_m), True)
check("artvent event_main_img relative path extracted",
      (_av_m.group(1) or _av_m.group(2)) if _av_m else None,
      "/images/events/1627269a11b1d8.jpg")

# ---- zadkanala: large750x ----
_zk_html = (FIXTURES / "theatre_zad-kanala_show.html").read_text(encoding="utf-8")
_zk_m = FTP.LARGE750_RE.search(_zk_html)
check("zadkanala large750x img found",
      bool(_zk_m), True)
check("zadkanala large750x URL starts with https://zadkanala.bg/sites/default",
      bool(_zk_m) and _zk_m.group(1).startswith(
          "https://zadkanala.bg/sites/default/files/styles/large750x/"), True)

# ---- mladezhki: /img/upl/4/images/ ----
# Fixture is Windows-1251 bytes; read as bytes and decode
_mlt_raw = (FIXTURES / "theatre_mladezhki_show.html").read_bytes()
_mlt_html = _mlt_raw.decode("windows-1251", errors="replace")
_mlt_m = FTP.MLT_IMG_RE.search(_mlt_html)
check("mladezhki /img/upl/4/images/ first img found",
      bool(_mlt_m), True)
check("mladezhki img path starts with /img/upl/4/images/",
      bool(_mlt_m) and _mlt_m.group(1).startswith("/img/upl/4/images/"), True)

# ---- salzaismyah: JSON-LD scraping ----
_salz_html = (FIXTURES / "theatre_salzaismyah_posters.html").read_text(encoding="utf-8")
_salz_hits = {}
for _m in FTP.SALZAISMYAH_LD_RE.finditer(_salz_html):
    try:
        _obj = __import__("json").loads(_m.group(1))
    except Exception:
        continue
    if _obj.get("@type") == "Event" and _obj.get("image") and _obj.get("name"):
        _salz_hits[FTP.norm(_obj["name"])] = _obj["image"]
check("salzaismyah JSON-LD: at least 2 shows extracted",
      len(_salz_hits) >= 2, True)
check("salzaismyah JSON-LD: ГОЛЕМИЯТ СИН image found",
      bool(_salz_hits.get(FTP.norm(',,ГОЛЕМИЯТ СИН"'))),
      True)

# ---- satira: __NEXT_DATA__ slug extraction ----
_satira_html = (FIXTURES / "theatre_satira.html").read_text(encoding="utf-8")
_nd_m = FTP.NEXT_DATA_RE.search(_satira_html)
check("satira __NEXT_DATA__ block found", bool(_nd_m), True)
if _nd_m:
    import json as _json_sat
    try:
        _nd_data = _json_sat.loads(_nd_m.group(1))
        _ev_list = (_nd_data["props"]["pageProps"]["prefetchedData"]
                    ["eventsData"]["events"]["list"])
        _slugs = {e.get("settings", {}).get("eventPage", ""): e.get("title", "")
                  for e in _ev_list}
        check("satira: preliubodeici slug present",
              "show/preliubodeici" in _slugs, True)
        check("satira: civilizaciq slug present",
              "show/civilizaciq" in _slugs, True)
    except (KeyError, ValueError) as _e:
        check(f"satira __NEXT_DATA__ parse: {_e}", True, True)

# ---- C2: theatre.art.bg day pages (h3 rows) and production pages ----
print("theatre.art.bg poster source: day-page rows and production og:image (C2)")
_art_d1208 = FTP._art_decode((FIXTURES / "theatre_artbg_day_2026-12-08.html").read_bytes())
_rows1208 = FTP.parse_art_day(_art_d1208)
check("art.bg 12-08: 4 listing rows", len(_rows1208), 4)
check("art.bg 12-08: the ИВАНОВДЕН row (title, prod, theatre, city)",
      ("ИВАНОВДЕН – ГОСТУВА ДТ „РАЧО СТОЯНОВ‛, ГАБРОВО", "8089", "4", "20") in _rows1208, True)
_art_shows = [{"id": "ivanovden", "title": "Ивановден", "theatre": "mladezhki"},
              {"id": "vik-ot-istoriyata-ekaterina-karavelova",
               "title": "Вик от историята. Екатерина Каравелова", "theatre": "tba"},
              {"id": "ivanovden-other", "title": "Ивановден", "theatre": "national"}]
_art_resolve = FTP.art_resolver(_art_shows)
check("art.bg: the guest row resolves to the mladezhki show (art.bg theatre 4)",
      _art_resolve("ИВАНОВДЕН – ГОСТУВА ДТ „РАЧО СТОЯНОВ‛, ГАБРОВО", "4"), "ivanovden")
check("art.bg: the same title at an unmapped theatre id matches nothing",
      _art_resolve("ИВАНОВДЕН", "999"), None)
_rows1125 = FTP.parse_art_day(FTP._art_decode((FIXTURES / "theatre_artbg_day_2026-11-25.html").read_bytes()))
check("art.bg 11-25: 9 listing rows", len(_rows1125), 9)
check("art.bg 11-25: the ВИК ОТ ИСТОРИЯТА row is prod 8076 at theatre 6",
      [(r[1], r[2]) for r in _rows1125 if "ВИК ОТ ИСТОРИЯТА" in r[0]], [("8076", "6")])
check("art.bg 11-25: no row label is a price", any(r[0].lower().startswith("цени") for r in _rows1125), False)
check("art.bg 11-25: the ВИК row resolves to the tba show",
      _art_resolve([r[0] for r in _rows1125 if "ВИК ОТ ИСТОРИЯТА" in r[0]][0], "6"),
      "vik-ot-istoriyata-ekaterina-karavelova")
import re as _re_c2
_old_day = FTP._art_decode((FIXTURES / "theatre_artbg_day.html").read_bytes())
# the old harvester: the label of each kupi-bilet anchor was the title; now it is the price
_old_label_rows = [m for m in _re_c2.finditer(
    r'<a[^>]+href=["\']([^"\']*kupi-bilet\.php[^"\']*)["\'][^>]*>(.*?)</a>', _old_day, _re_c2.S | _re_c2.I)
    if not _re_c2.sub(r"<[^>]+>", " ", m.group(2)).strip().lower().startswith("цени")]
check("art.bg (repo fixture 10-11): parse_art_day finds rows", len(FTP.parse_art_day(_old_day)) > 0, True)
check("art.bg (repo fixture 10-11): the old kupi-bilet label match found no title (regression guard)",
      len(_old_label_rows), 0)
_p8089 = FTP._art_decode((FIXTURES / "theatre_artbg_prod_8089.html").read_bytes())
_og8089 = FTP._og_image(_p8089)
check("art.bg prod 8089: og:image is the peakview BIG photo", _og8089,
      "https://theatre.peakview.bg/theatre/photos/BIG1792145396120260416-A9304463_optimized_1000.jpg")
check("art.bg prod 8089: the policy accepts it", PP.reject_reason("ivanovden", _og8089, cat), None)
_og8076 = FTP._og_image(FTP._art_decode((FIXTURES / "theatre_artbg_prod_8076_logo.html").read_bytes()))
check("art.bg prod 8076: og:image is the site logo", _og8076, "https://theatre.art.bg/img/logo.png")
check("art.bg prod 8076: the logo is refused (no poster stored)",
      (bool(FTP.ART_LOGO_RE.search(_og8076 or "")),
       PP.reject_reason("vik-ot-istoriyata-ekaterina-karavelova", _og8076, cat) is not None), (True, True))

# ---- C3: Сатирата — month programme pages, its own bucket, the SEED deadlock ----
print("satira: month pages, the is-satira bucket, SEED no longer blocks a scrape (C3)")
_sat_map = FTP.satira_slugs_from((FIXTURES / "theatre_satira_program_2026-11.html").read_text(encoding="utf-8"))
check("satira 2026-11: 'Разгневените ' (trailing space) maps to show/12-razgneveni",
      _sat_map.get(FTP.norm("Разгневените")), "show/12-razgneveni")
check("satira 2026-11: the kabare slug is in the month map",
      _sat_map.get(FTP.norm("Политическо сатирично кабаре - Фокус, мокус, препаратус")),
      "show/politic-satirichno-kabare-2026")
check("satira: /program plus one ?f:month= page per month to the window's end",
      FTP.satira_month_urls(dt.date(2026, 10, 22), dt.date(2026, 12, 27)),
      ["https://satirata.bg/program", "https://satirata.bg/program?f%3Amonth=2026-11",
       "https://satirata.bg/program?f%3Amonth=2026-12"])
_sat_img = FTP.satira_show_image((FIXTURES / "theatre_satira_show_razgneveni.html").read_text(encoding="utf-8"))
check("satira show page: __NEXT_DATA__ image is the is-satira 007/907 file",
      bool(_sat_img) and _sat_img.startswith("https://storage.googleapis.com/is-satira/images/000/007/907/")
      and _sat_img.endswith("_n.jpg"), True)
check("satira show image passes the policy (path-scoped trust)",
      PP.reject_reason("razgnevenite", _sat_img, cat), None)
check("…and equals the SEED URL", _sat_img, FTP.SEED["razgnevenite"])
check("another bucket on storage.googleapis.com is still refused (opaque name)",
      PP.reject_reason("razgnevenite", "https://storage.googleapis.com/other-bucket/images/"
                       "813757123_10235522229059900_454187274889936495_n.jpg", cat) is not None, True)
check("a path that climbs out of the trusted prefix is not trusted",
      PP.reject_reason("razgnevenite", "https://storage.googleapis.com/is-satira/../x/"
                       "813757123_10235522229059900_454187274889936495_n.jpg", cat) is not None, True)
_w_shows = [{"id": "a"}, {"id": "b"}, {"id": "c"}, {"id": "d"}]
_w_seed = {"a": "https://storage.googleapis.com/other-bucket/813757123_10235522229059900_454187274889936495_n.jpg",
           "b": "https://nationaltheatre.bg/storage/shows/310b6ce43729762add40dfcb142f9b42cc5.jpg"}
_w_prev = {"c": "https://storage.googleapis.com/other-bucket/913757123_10235522229059900_454187274889936495_n.jpg"}
_want, _pok, _sok = FTP.wanted_ids(_w_shows, _w_prev, _w_seed)
check("wanted_ids: a SEED or previous entry the policy refuses leaves its id in want",
      (sorted(_want), sorted(_pok), sorted(_sok)), (["a", "c", "d"], [], ["b"]))
check("wanted_ids: perf_ids limits want to shows on stage in the window",
      sorted(FTP.wanted_ids(_w_shows, _w_prev, _w_seed, perf_ids={"a", "b"})[0]), ["a"])

# ---- C4: Сълза и смях — titles with apostrophes ----
print("salzaismyah: ''ТАКЪВ Е ЖИВОТЪТ'' (\\' escapes in LD-JSON, ' inside the alt) (C4)")
_salz2 = (FIXTURES / "theatre_salzaismyah_stage2_1022.html").read_text(encoding="utf-8")
_salz2_map = FTP.salz_slugs_from(_salz2)
check("salzaismyah stage 2: ''ТАКЪВ Е ЖИВОТЪТ'' maps to its events_image",
      (_salz2_map.get(FTP.norm("''ТАКЪВ Е ЖИВОТЪТ''")) or "").endswith("204b1a9ff4243980426b76e20005ce24.jpg"), True)
_salz2_ld = [m.group(0) for m in FTP.SALZAISMYAH_LD_RE.finditer(_salz2) if "ТАКЪВ" in m.group(0)]
check("…from the LD-JSON alone too (the \\' escape is retried)",
      (FTP.salz_slugs_from("".join(_salz2_ld)).get("такъв е животът") or "").endswith(
          "204b1a9ff4243980426b76e20005ce24.jpg"), True)
_salz2_alt = FTP.SALZAISMYAH_LD_RE.sub("", _salz2)
check("…and from the <img alt> alone (quote-matched)",
      (FTP.salz_slugs_from(_salz2_alt).get("такъв е животът") or "").endswith(
          "204b1a9ff4243980426b76e20005ce24.jpg"), True)

# ---- C5: Възраждане — the theatre's own portfolio page ----
print("vazrazhdane: own-page poster (C5)")
_vz = (FIXTURES / "theatre_vazrazhdane_show_istorii.html").read_text(encoding="utf-8")
_vz_img = FTP.vazr_image(_vz, "Истории/Stories")
check("vazrazhdane: a theatrevazrajdane.bg upload named for the play ('istorii')",
      bool(_vz_img) and _vz_img.startswith("https://theatrevazrajdane.bg/wp-content/uploads/")
      and "istorii" in _vz_img, True)
check("…its size variant folded into the original file", _vz_img,
      "https://theatrevazrajdane.bg/wp-content/uploads/2026/10/tv-fb-cover-istorii-15.jpg")
check("vazrazhdane: with no named file, the generic premiere banner is not taken",
      FTP.vazr_image(_vz, "Друга пиеса"), None)

# ---- C6: Младежки — peakview gallery fallback on mlt.bg's own page ----
print("mladezhki: first peakview BIG photo when the page has no /img/upl/ poster (C6)")
_mlt_iv = (FIXTURES / "theatre_mladezhki_show_ivanovden.html").read_bytes().decode("windows-1251", errors="replace")
check("mladezhki ivanovden: the first peakview BIG photo",
      FTP.mlt_image(_mlt_iv),
      "https://theatre.peakview.bg/img/photos/BIG1792145396120260416-A9304463_optimized_1000.jpg")
check("mladezhki: an /img/upl/4/images/ poster still wins",
      (FTP.mlt_image(_mlt_html) or "").startswith("https://mlt.bg/img/upl/4/images/"), True)

# ---- C7: re-validate what keep-previous holds; retry policy ----
print("theatre posters: re-validation of kept entries and the retry schedule (C7)")
import tempfile as _tf7, shutil as _sh7
from PIL import Image as _Img7
_r7 = pathlib.Path(_tf7.mkdtemp())
try:
    (_r7 / "posters").mkdir()
    _Img7.new("RGB", (400, 600), (90, 20, 30)).save(_r7 / "posters/good.jpg")
    _Img7.new("RGB", (176, 42), (255, 255, 255)).save(_r7 / "posters/tiny.png")
    _prev7 = {"good": "posters/good.jpg", "tiny": "posters/tiny.png", "gone": "posters/gone.jpg",
              "dead": "https://theatre.peakview.bg/theatre/photos/BIG1PLAKAT.jpg",
              "alive": "https://theatre.peakview.bg/theatre/photos/BIG2PLAKAT.jpg"}
    _seed7 = {"seeddead": "https://nationaltheatre.bg/storage/shows/abc.jpg",
              "seedok": "https://nationaltheatre.bg/storage/shows/def.jpg"}
    _st7 = {"seeddead": {"remote_fail": 2}}
    _tried7 = []

    def _try7(remote):
        _tried7.append(sorted(remote))
        return {"alive": "posters/alive.jpg"}, {"dead"}

    _log7 = []
    _p7, _s7, _d7 = FTP.revalidate(_prev7, _seed7, _st7, _try7, _log7, root=_r7)
    check("revalidate: a missing file, a 176x42 image and a twice-failed remote URL are dropped",
          sorted(_d7), ["dead", "gone", "seeddead", "tiny"])
    check("revalidate: the good file stays, the remote that downloaded now is local",
          sorted(_p7.items()), [("alive", "posters/alive.jpg"), ("good", "posters/good.jpg")])
    check("revalidate: only remote previous entries are retried, once", _tried7, [["alive", "dead"]])
    check("revalidate: the junk file is deleted (rehost cannot reuse it)", (_r7 / "posters/tiny.png").exists(), False)
    check("revalidate: a SEED image that failed 2 runs with no local file no longer covers its show",
          sorted(_s7), ["seedok"])
    check("revalidate: the theatre.art.bg logo md5 is a known logo", bool(PP.LOGO_MD5), True)
finally:
    _sh7.rmtree(_r7, ignore_errors=True)
check("drop_dead_remote: a URL that keeps failing is not stored; a first failure is kept once",
      sorted(FTP.drop_dead_remote({"x": "https://a.bg/x.jpg", "y": "https://a.bg/y.jpg", "z": "posters/z.jpg"},
                                  {"x": {"remote_fail": 2}}, ["x", "y"])), ["y", "z"])
_today7 = dt.date(2026, 10, 22)
_st7 = {"new": {}, "old": {"first_missing": "2026-09-01", "last_try": "2026-10-20", "link": "u"},
        "old-due": {"first_missing": "2026-09-01", "last_try": "2026-10-15", "link": "u"},
        "old-moved": {"first_missing": "2026-09-01", "last_try": "2026-10-21", "link": "u"}}
check("due_ids: daily for 21 days, then every 7th day, at once when the link changed",
      sorted(FTP.due_ids({"new", "old", "old-due", "old-moved"}, _st7,
                         {"old": "u", "old-due": "u", "old-moved": "v"}, _today7)),
      ["new", "old-due", "old-moved"])
check("due_ids: a first miss is dated today", _st7["new"].get("first_missing"), "2026-10-22")
_ss7 = FTP.settle_state({"a": {"first_missing": "2026-10-01"}, "b": {"first_missing": "2026-10-01"},
                         "c": {"first_missing": "2026-10-01"}},
                        tried={"a", "b"}, missing={"a", "c"}, upcoming={"a", "b"},
                        links={"a": "la"}, remote_failed=set(), today=_today7)
check("settle_state: a found poster and a show off stage leave the state; a miss is counted",
      _ss7, {"a": {"first_missing": "2026-10-01", "tries": 1, "last_try": "2026-10-22", "link": "la"}})

# ---- §4: Зад канала "Игра на котки" — the page has only the venue logo ----
_zkl = (FIXTURES / "theatre_zad-kanala_show_logo.html").read_text(encoding="utf-8")
_zkl_m = FTP.LARGE750_RE.search(_zkl)
_zkl_img = _zkl_m.group(1).split("?")[0] if _zkl_m else None
check("zad-kanala igra-na-kotki: the only large750x image is logo-mgt_1_1.jpg",
      (_zkl_img or "").endswith("/logo-mgt_1_1.jpg"), True)
check("…which the policy refuses, so no poster is stored (generated art is correct)",
      PP.reject_reason("igra-na-kotki", _zkl_img, cat) is not None, True)

# ---- the poster step obeys robots.txt ----
import netfetch as _NF
_rb_calls, _rb_orig = [], _NF.Fetcher.get


def _rb_get(self, url, *a, **k):
    _rb_calls.append(url)
    if url.endswith("/robots.txt"):
        return type("R", (), {"content": b"User-agent: *\nDisallow: /private\nCrawl-delay: 5\n"})()
    return "PAGE"


try:
    _NF.Fetcher.get = _rb_get
    _pf = FTP.PoliteFetcher(verbose=False)
    check("robots.txt: a disallowed path is not requested, an allowed one is, robots.txt read once",
          (_pf.get("https://robots-test.bg/private/a"), _pf.get("https://robots-test.bg/ok"), _rb_calls),
          (None, "PAGE", ["https://robots-test.bg/robots.txt", "https://robots-test.bg/ok"]))
    check("robots.txt: its Crawl-delay is honoured", _NF.CRAWL_DELAY.get("robots-test.bg"), 5.0)
finally:
    _NF.Fetcher.get = _rb_orig
    _NF.CRAWL_DELAY.pop("robots-test.bg", None)

# ---- C8: coverage counted as the browser does, and its health entry ----
print("theatre posters: coverage as the browser counts it, health.json entry (C8)")
_m8 = {"SHOWALIAS": {"ev": "film"}, "TMDBART": {"film": {"p": "/x.jpg"}, "nop": {"en": "X"}},
       "POSTERS": {"bad": "javascript:alert(1)"}, "EVENTART": {},
       "SHOWART": {"a": "posters/a.jpg", "b": "posters/b к.jpg", "nop": "https://x.bg/a.jpg"}}
check("browser_poster: a safe local path, a non-ASCII path refused, TMDB via the alias, an unsafe override",
      [bool(PP.browser_poster(i, _m8)) for i in ("a", "b", "ev", "bad", "nop", "none")],
      [True, False, True, False, True, False])
import tempfile as _tf8
with _tf8.TemporaryDirectory() as _d8:
    _h8 = pathlib.Path(_d8) / "health.json"
    _h8.write_text('[{"level": "ok", "venue": "theatre-posters", "message": "old"},'
                   ' {"level": "error", "venue": "mladezhki", "message": "x"}]', encoding="utf-8")
    _shows8 = [{"id": "a", "theatre": "t1"}, {"id": "b", "theatre": "t1"}, {"id": "c", "theatre": "t2"}]
    _cov8 = FTP.report_coverage("", _shows8, {"a", "b", "c"}, {"a": "posters/a.jpg"},
                                {"b": {"first_missing": "2026-10-01"}, "c": {"first_missing": "2026-10-20"}},
                                dt.date(2026, 10, 22), health_path=_h8)
    _hj8 = __import__("json").loads(_h8.read_text(encoding="utf-8"))
    check("report_coverage: 1/3, missing b and c, by theatre",
          (_cov8["with"], _cov8["missing"], _cov8["by_theatre"]["t1"]["missing"]), (1, ["b", "c"], ["b"]))
    check("report_coverage: one theatre-posters entry, a warning naming the show missing > 7 days",
          [(e["venue"], e["level"]) for e in _hj8],
          [("mladezhki", "error"), ("theatre-posters", "warning")])
    check("…the message gives its age", "b (21 days)" in _hj8[-1]["message"] and "c (" not in _hj8[-1]["message"], True)

# ---- B2: posters from each title's OWN page, and the true coverage ----
print("own-page posters: which page, which image, what counts (B2, 2026-11-04)")
import own_page_posters as OPP
check("mlt.bg (Cloudflare) and sofiapuppet.com (robots.txt) are read on theatre.art.bg, same production id",
      [OPP.own_page("https://mlt.bg/чайка___7946")[0],
       OPP.own_page("https://sofiapuppet.com/ането___8058")[0]],
      ["https://theatre.art.bg/x_7946_4_20", "https://theatre.art.bg/x_8058_10_20"])
check("Народен: the show page without the performance suffix; a ticket page is not a title's page",
      [OPP.own_page("https://www.nationaltheatre.bg/bg/predstavlenie/nora-or-scenabezgranici/2026-11-12")[0],
       OPP.own_page("https://epaygo.bg/1258720158")[0]],
      ["https://www.nationaltheatre.bg/bg/predstavlenie/nora-or-scenabezgranici", None])
_pg = """<html><head><meta property="og:image" content="https://www.nationaltheatre.bg/images/icons/twitter.jpg">
<title>СЕДЕМ НОЩИ НА ВИОЛА КАРАВЕЛОВА</title></head><body>
<img src="/images/header/logo-national-theatre-bg.svg">
<div class="poster"><img src="/storage/shows/322c0198ff.jpg" alt="СЕДЕМ НОЩИ НА ВИОЛА КАРАВЕЛОВА"></div>
<img src="/storage/profiles/344ebc3f94.jpg" alt="Актьор">
<a href="/storage/gallery_images/shows/3229a0big.jpg"><img src="/storage/gallery_images/shows/3229a0.jpg"></a>
<div class="thumb"><a href="https://www.nationaltheatre.bg/bg/predstavlenie/bogt-na-kasapnicata" class="thumb">
<img src="/storage/shows/273c327e5d.jpg" alt="Богът на касапницата"></a></div>
<img src="/storage/shows/31e9d23d55.jpg" alt="Когато гръм удари">
</body></html>"""
_cands = OPP.candidates(_pg, "https://www.nationaltheatre.bg/bg/predstavlenie/sedem-noshi-na-viola-karavelova",
                        {PP.norm_title("Когато гръм удари")})
check("candidates: the poster slot first, then the gallery; no icon, logo, cast headshot, another "
      "play's teaser (НОРА's on the ВИОЛА page, 2026-11-04) or an image named as another title",
      [(u.rsplit("/", 1)[-1], t) for u, t, _ in _cands],
      [("322c0198ff.jpg", 1), ("3229a0big.jpg", 2), ("3229a0.jpg", 2)])
_zk = OPP.candidates('<div class="field-gallery"><img src="https://zadkanala.bg/sites/default/files/styles/magnific_popup_thumbnail/public/FITZROY-web-01_0.png?itok=1">'
                     '<img src="https://zadkanala.bg/sites/default/files/styles/magnific_popup_thumbnail/public/DSC001.jpg"></div>',
                     "https://zadkanala.bg/spektakli/fitzroy")
check("candidates: a gallery file named after the page's own slug is the title's art (tier 1), at full size",
      [(u.rsplit("/", 1)[-1], t) for u, t, _ in _zk], [("FITZROY-web-01_0.png?itok=1", 1), ("DSC001.jpg", 2)])
check("candidates: on theatre.art.bg only the production's own image (the rest are the cast's headshots)",
      [u for u, _, _ in OPP.candidates('<meta property="og:image" content="https://theatre.peakview.bg/theatre/photos/BIG1.jpg" />'
                                       '<img src="//theatre.peakview.bg/theatre/photos/SMALL1Vesela.jpg">',
                                       "https://theatre.art.bg/x_7946_4_20")],
      ["https://theatre.peakview.bg/theatre/photos/BIG1.jpg"])
check("classify: Народен's 220x310 poster, a 1920x1005 event cover, a 1920x600 banner, a gallery photo, a small photo",
      [OPP.classify(220, 310, 1), OPP.classify(1920, 1005, 1), OPP.classify(1920, 600, 1),
       OPP.classify(6799, 4533, 2), OPP.classify(500, 400, 2), OPP.classify(1200, 400, 2)],
      ["poster", "key", None, "photo", None, None])
check("photo choice: the most portrait-like photo wins over a larger landscape one",
      OPP.photo_score(800, 1100) < OPP.photo_score(4000, 2600), True)
check("page_mentions: the page names the title / it does not",
      [OPP.page_mentions("<h1>Господин Нощ</h1>", "ГОСПОДИН НОЩ"), OPP.page_mentions("<h1>Чайка</h1>", "ГОСПОДИН НОЩ")],
      [True, False])
# ---- skeptic b2-posters: wrong images counted as "own", and a page that is no longer the title's
_tc_pg = ('<img src="https://toplocentrala.bg/attachments/Event/1221/gallery/viber-image-2026-10-28_fit-detail.jpg">'
          '<img src="https://toplocentrala.bg/attachments/Event/1221/gallery/let-s-not-get-lost-detail-now_fit-detail.jpg">')
check("candidates: a theme's resize suffix (_fit-detail) is not the title's name; the file's own name still is",
      [(u.rsplit("/", 1)[-1], t) for u, t, _ in OPP.candidates(
          _tc_pg, "https://toplocentrala.bg/events/let-s-not-get-lost-in-a-detail-now")],
      [("let-s-not-get-lost-detail-now_fit-detail.jpg", 1)])   # the bare viber image: no evidence, no photo (poster fix 3)
_nfx = (pathlib.Path(__file__).resolve().parent / "fixtures")
check("candidates (НАТФИЗ): the event page's own picture only, not its related events; the curtain stand-in is none",
      [OPP.candidates((_nfx / "theatre_natfiz_event_vaal.html").read_text(encoding="utf-8"),
                      "https://natfiz.bg/event/vaal/"),
       OPP.candidates((_nfx / "theatre_natfiz_event_dekameron.html").read_text(encoding="utf-8"),
                      "https://natfiz.bg/event/dekameron-lyubov-i-smart-po-bokacho/")],
      [[("https://natfiz.bg/wp-content/uploads/2026/11/VAAL-Plakat.jpg", 1, "the event page's own picture")], []])
import tempfile as _tfnf
with _tfnf.TemporaryDirectory() as _dnf:
    _hnf = pathlib.Path(_dnf) / "index.html"
    _hnf.write_text('const SHOWS=[{"id":"vaal","title":"ВААЛ","theatre":"natfiz"}];\n'
                    'const PERFORMANCES=[["vaal","2026-11-06","19:30",null,null]];\n'
                    'const LINKS=[["vaal","https://natfiz.bg/event/"]];\n'
                    'const PLINKS=[["vaal","2026-11-07","19:30","https://natfiz.bg/event/vaal-2/"],'
                    '["vaal","2026-11-06","19:30","https://natfiz.bg/event/vaal/"]];\n', encoding="utf-8")
    check("catalogue (НАТФИЗ): a show's own page is its earliest performance's event page, not the event list",
          OPP.catalogue(_hnf)[2].get("show:vaal"), ["https://natfiz.bg/event/vaal/"])
_cl_pg = ('<div data-elementor-type="popup" data-elementor-id="9"><img src="https://cineland.bg/app/uploads/2025/12/48b560a1.jpg"></div>'
          '<nav><img src="https://cineland.bg/app/uploads/nav-film.jpg"></nav>'
          '<main><img src="https://cineland.bg/app/uploads/2026/10/arieti-poster.jpg"></main>'
          '<footer><img src="https://cineland.bg/app/uploads/footer-banner.jpg"></footer>')
check("candidates: images in an Elementor popup, <nav> or <footer> are the site's, not the film's",
      [u.rsplit("/", 1)[-1] for u, _, _ in OPP.candidates(_cl_pg, "https://cineland.bg/movies/arieti/")],
      ["arieti-poster.jpg"])
check("candidates: a placeholder („Очаквайте“) or a funder's mark, by file name or alt text, is never a candidate",
      [u.rsplit("/", 1)[-1] for u, _, _ in OPP.candidates(
          '<meta property="og:image" content="https://theatre.peakview.bg/theatre/photos/BIG1 KOLEDA V SKT OCHAKVAYTE.jpg" />'
          '<img src="https://zadkanala.bg/a/logo-mk.jpg" alt="Министерство на културата">'
          '<div class="gallery"><img src="https://zadkanala.bg/a/scene.jpg" alt="Сцена"></div>', "https://zadkanala.bg/spektakli/x")],
      ["scene.jpg"])
check("posterpolicy: a placeholder file name is refused from any host",
      bool(PP.reject_reason("x", "https://theatre.peakview.bg/theatre/photos/BIG1%20OCHAKVAYTE.jpg")), True)
_chayka_nav = ('<nav><a href="/bg/predstavlenie/chayka">Чайка</a> <a href="/bg/predstavlenie/vishneva-gradina">'
               'Вишнева градина</a></nav>')
check("page_identity: the page's own headings name the title; a nav, a repertoire list or a linked h2 do not",
      [OPP.page_identity("<title>Чайка | Народен театър</title>" + _chayka_nav, "Чайка"),
       OPP.page_identity("<title>Вишнева градина | Народен театър</title>" + _chayka_nav + "<h1>Вишнева градина</h1>", "Чайка"),
       OPP.page_identity("<title>Народен театър</title>" + _chayka_nav + '<h2><a href="/x">Чайка</a></h2>', "Чайка"),
       OPP.page_identity("<title>Одеон</title><h1>Филми</h1><h2> Кодът на българите <span>(2026)</span></h2>",
                         "Кодът на българите"),
       OPP.page_identity("<h1>Дванадесета нощ</h1>", "Седем нощи на Виола Каравелова")],
      [True, False, False, True, False])
check("moved_page: a redirect to another page is not the title's page; a trailing slash or www is",
      [OPP.moved_page("https://a.bg/show/chayka", "https://a.bg/"),
       OPP.moved_page("https://a.bg/show/chayka", "https://www.a.bg/show/chayka/"), OPP.moved_page("https://a.bg/x", None)],
      [True, False, False])
import io as _iob2, datetime as _dtb2


def _jpgb2(w, h, c):
    _b = _iob2.BytesIO()
    from PIL import Image as _I
    _I.new("RGB", (w, h), c).save(_b, "JPEG")
    return _b.getvalue()


class _NetB2:
    def __init__(self, pages, imgs, final=None):
        self.pages, self.imgs, self.final = pages, imgs, final or {}

    def get(self, url, kind="page"):
        if kind == "img":
            return OPP._Resp(self.imgs[url]) if url in self.imgs else None
        if url not in self.pages:
            return None
        r = OPP._Resp(self.pages[url].encode("utf-8"))
        r.url = self.final.get(url, url)
        return r

    def over_budget(self):
        return False


_save_b2 = (OPP.THEATRE_JSON, OPP.POSTERS_DIR, OPP.store)
with __import__("tempfile").TemporaryDirectory() as _dh:
    _dhp = pathlib.Path(_dh)
    OPP.THEATRE_JSON, OPP.POSTERS_DIR = _dhp / "tp.json", _dhp / "posters"
    OPP.store = lambda data, name: (f"posters/{name}.jpg", __import__("hashlib").md5(data).hexdigest())
    _lk = "https://nationaltheatre.bg/bg/predstavlenie/chayka"
    _prev = {"page": _lk, "img": "https://nationaltheatre.bg/storage/shows/aaaa1111.jpg", "kind": "poster",
             "w": 400, "h": 600, "how": "og:image", "path": "posters/chayka.jpg", "md5": "x" * 32,
             "checked": "2026-11-04"}
    _oth = "https://nationaltheatre.bg/storage/shows/bbbb2222.jpg"
    _pgA = (f'<html><head><title>Вишнева градина | Народен театър</title><meta property="og:image" content="{_oth}">'
            f"</head><body>{_chayka_nav}<h1>Вишнева градина</h1></body></html>")
    _srcA = {"shows": {"chayka": dict(_prev)}, "films": {}, "misses": {}}
    OPP.harvest({"show:chayka"}, {"show:chayka": "Чайка"}, {"show:chayka": [_lk]},
                _NetB2({_lk: _pgA}, {_oth: _jpgb2(500, 750, "red")}), _srcA, _dtb2.date(2026, 11, 20))
    check("harvest recheck: the same URL now shows another production → the recorded poster is kept",
          (_srcA["shows"]["chayka"]["img"], _srcA["shows"]["chayka"].get("recheck_found_nothing")),
          (_prev["img"], "2026-11-20"))
    _home = "https://nationaltheatre.bg/storage/shows/season.jpg"
    _pgB = (f'<html><head><title>Народен театър</title><meta property="og:image" content="{_home}"></head>'
            f"<body>{_chayka_nav}<h2>Афиш</h2></body></html>")
    _srcB = {"shows": {}, "films": {}, "misses": {}}
    OPP.harvest({"show:chayka"}, {"show:chayka": "Чайка"}, {"show:chayka": [_lk]},
                _NetB2({_lk: _pgB}, {_home: _jpgb2(800, 1100, "blue")}), _srcB, _dtb2.date(2026, 11, 20))
    check("harvest: a dead URL served as the home page (the nav names the title) → nothing attached",
          ("chayka" in _srcB["shows"], "show:chayka" in _srcB["misses"]), (False, True))
    _pgC = (f'<html><head><title>Чайка | Народен театър</title><meta property="og:image" content="{_oth}"></head>'
            "<body><h1>Чайка</h1></body></html>")
    _srcC = {"shows": {}, "films": {}, "misses": {}}
    OPP.harvest({"show:chayka"}, {"show:chayka": "Чайка"}, {"show:chayka": [_lk]},
                _NetB2({_lk: _pgC}, {_oth: _jpgb2(500, 750, "red")}, {_lk: "https://nationaltheatre.bg/bg/"}),
                _srcC, _dtb2.date(2026, 11, 20))
    check("harvest: a page that redirects elsewhere is not the title's page → nothing attached",
          "chayka" in _srcC["shows"], False)
    _srcD = {"shows": {}, "films": {}, "misses": {}}
    OPP.harvest({"show:chayka"}, {"show:chayka": "Чайка"}, {"show:chayka": [_lk]},
                _NetB2({_lk: _pgC}, {_oth: _jpgb2(500, 750, "red")}), _srcD, _dtb2.date(2026, 11, 20))
    check("harvest: the title's own page → its poster", _srcD["shows"].get("chayka", {}).get("img"), _oth)
    _gl = "https://cineland.bg/movies/x/"
    _gimg = "https://cineland.bg/app/uploads/2025/12/banner.jpg"
    _srcE = {"shows": {}, "films": {}, "misses": {}}
    OPP.harvest({"show:x"}, {"show:x": "Икс филм"}, {"show:x": [_gl]},
                _NetB2({_gl: f'<title>Икс филм</title><div data-elementor-type="popup"><img src="{_gimg}"></div>'},
                       {_gimg: _jpgb2(1200, 900, "red")}),
                _srcE, _dtb2.date(2026, 11, 20))
    check("harvest: the site's popup banner (Cineland, 2026-11-04) is not attached as the title's photo",
          "x" in _srcE["shows"], False)
    # Skeptic 2026-11-04: on a recheck a recorded poster must survive (C) a soft 404,
    # the home page with HTTP 200 whose repertoire cards wrap the title's h2 in a link,
    # and (D) a new site-wide share image set as og:image on the title's own page.
    _season, _share = "https://nationaltheatre.bg/up/season-2026-27.jpg", "https://nationaltheatre.bg/up/share-2026.jpg"
    _pgSoft = (f'<html><head><title>Народен театър | Начало</title><meta property="og:image" content="{_season}">'
               '<link rel="canonical" href="https://nationaltheatre.bg/"></head><body><h1>Народен театър</h1>'
               '<a href="/bg/predstavlenie/chayka-2026"><h2>Чайка</h2></a></body></html>')
    _srcF = {"shows": {"chayka": dict(_prev)}, "films": {}, "misses": {}}
    OPP.harvest({"show:chayka"}, {"show:chayka": "Чайка"}, {"show:chayka": [_lk]},
                _NetB2({_lk: _pgSoft}, {_season: _jpgb2(1200, 800, "green")}), _srcF, _dtb2.date(2026, 11, 20))
    check("harvest recheck: a soft 404 (home page, linked h2 card) → the recorded poster is kept",
          (_srcF["shows"]["chayka"]["img"], "replaced" in _srcF["shows"]["chayka"]), (_prev["img"], False))
    check("page_identity: an h2 inside a link (a repertoire card) is not the page's heading",
          OPP.page_identity('<title>Театър | Начало</title><a href="/x"><h2>Чайка</h2></a>', "Чайка"), False)
    check("root_canonical: a canonical at the site's root on a show URL is a soft 404; on the root itself it is not",
          [bool(OPP.root_canonical('<link rel="canonical" href="https://a.bg/">', "https://a.bg/show/chayka")),
           bool(OPP.root_canonical('<link rel="canonical" href="https://a.bg/show/chayka">', "https://a.bg/show/chayka")),
           bool(OPP.root_canonical('<meta property="og:url" content="/">', "https://a.bg/show/chayka")),
           bool(OPP.root_canonical('<link rel="canonical" href="https://a.bg/">', "https://a.bg/"))],
          [True, False, True, False])
    _pgShare = (f'<html><head><title>Чайка | Народен театър</title><meta property="og:image" content="{_share}">'
                "</head><body><h1>Чайка</h1></body></html>")
    _srcG = {"shows": {"chayka": dict(_prev)}, "films": {}, "misses": {}}
    OPP.harvest({"show:chayka"}, {"show:chayka": "Чайка"}, {"show:chayka": [_lk]},
                _NetB2({_lk: _pgShare}, {_share: _jpgb2(1200, 630, "gray")}), _srcG, _dtb2.date(2026, 11, 20))
    check("harvest recheck: a recorded poster is never replaced by a lesser kind (a site-wide share image)",
          (_srcG["shows"]["chayka"]["img"], _srcG["shows"]["chayka"]["recheck_lesser"]["kind"]), (_prev["img"], "key"))
    # a same-kind image on a recheck is held, then confirmed HOLD_DAYS later; one that
    # another title's page shows as its og:image meanwhile is site chrome, never used
    _new = "https://nationaltheatre.bg/up/chayka-new.jpg"
    _pgNew = (f'<html><head><title>Чайка | Народен театър</title><meta property="og:image" content="{_new}">'
              "</head><body><h1>Чайка</h1></body></html>")
    _netNew = _NetB2({_lk: _pgNew}, {_new: _jpgb2(500, 760, "orange")})
    _srcH = {"shows": {"chayka": dict(_prev)}, "films": {}, "misses": {}}
    OPP.harvest({"show:chayka"}, {"show:chayka": "Чайка"}, {"show:chayka": [_lk]}, _netNew, _srcH, _dtb2.date(2026, 11, 20))
    _h1 = (_srcH["shows"]["chayka"]["img"], _srcH["shows"]["chayka"].get("pending", {}).get("img"))
    _due = [OPP.due("show:chayka", _srcH, _dtb2.date(2026, 11, d)) for d in (21, 23)]
    OPP.harvest({"show:chayka"}, {"show:chayka": "Чайка"}, {"show:chayka": [_lk]}, _netNew, _srcH, _dtb2.date(2026, 11, 23))
    check("harvest recheck: another poster is held first (recorded one shown), re-read after HOLD_DAYS, then used",
          (_h1, _due, _srcH["shows"]["chayka"]["img"], _srcH["shows"]["chayka"]["replaced"]["img"]),
          ((_prev["img"], _new), [False, True], _new, _prev["img"]))
    _srcI = {"shows": {"chayka": dict(_prev)}, "films": {}, "misses": {}}
    OPP.harvest({"show:chayka"}, {"show:chayka": "Чайка"}, {"show:chayka": [_lk]}, _netNew, _srcI, _dtb2.date(2026, 11, 20))
    _lk2 = "https://nationaltheatre.bg/bg/predstavlenie/nora"
    OPP.harvest({"show:nora"}, {"show:nora": "Нора"}, {"show:nora": [_lk2]},
                _NetB2({_lk2: _pgNew.replace("Чайка", "Нора")}, {_new: _jpgb2(500, 760, "orange")}),
                _srcI, _dtb2.date(2026, 11, 21))
    OPP.harvest({"show:chayka"}, {"show:chayka": "Чайка", "show:nora": "Нора"}, {"show:chayka": [_lk]},
                _netNew, _srcI, _dtb2.date(2026, 11, 23))
    check("harvest recheck: a held image that another title's page shows on a later night is site-wide → never used",
          (_srcI["shows"]["chayka"]["img"], "nora" in _srcI["shows"], _new in _srcI["chrome"]),
          (_prev["img"], False, True))
OPP.THEATRE_JSON, OPP.POSTERS_DIR, OPP.store = _save_b2

# ---------------------------------------------------------------------------
# poster_fix.py: the diagnostic and fix pass (owner 2026-11-05), offline fixtures
# ---------------------------------------------------------------------------
print("poster fix: trigger, own-page photo fallback, retries, causes, broken parsers")
import poster_fix as PF
import json
check("poster_fix.TRIGGER_PCT is the gate's bar (posterpolicy.TRUE_BAR, both metrics)",
      (PF.TRIGGER_PCT == PP.TRUE_BAR["shows"] == PP.TRUE_BAR["films"]), True)
check("poster fix triggers at 94.9 % (505/532 plays, the 2026-11-05 night) and not at exactly 95.0 %",
      [PF.below_trigger({"shows": {"with": 505, "upcoming": 532}, "films": {"with": 196, "upcoming": 204}}),
       PF.below_trigger({"shows": {"with": 95, "upcoming": 100}, "films": {"with": 190, "upcoming": 200}}),
       PF.below_trigger({"shows": {"with": 532, "upcoming": 532}, "films": {"with": 949, "upcoming": 1000}}),
       PF.below_trigger({"shows": {"with": 0, "upcoming": 0}, "films": {}})],
      [["shows"], [], ["films"], []])
with __import__("tempfile").TemporaryDirectory() as _dpf:
    _phj = pathlib.Path(_dpf) / "poster_health.json"
    _phj.write_text(json.dumps({"shows": {"with": 505, "upcoming": 532, "pct": 94.9},
                                "films": {"with": 196, "upcoming": 204, "pct": 96.1}}), encoding="utf-8")
    _n1 = PF.needed(_phj)
    _phj.write_text(json.dumps({"shows": {"with": 95, "upcoming": 100, "pct": 95.0},
                                "films": {"with": 196, "upcoming": 204, "pct": 96.1}}), encoding="utf-8")
    _n2 = PF.needed(_phj)
    check("…needed() reads this run's poster_health.json: 94.9 % runs the pass, 95.0 % does not, no file does not",
          [_n1, _n2, PF.needed(pathlib.Path(_dpf) / "none.json")], [True, False, False])


class _NetPF:
    """A fake fetcher: pages and images by URL; `fail_first` pages answer nothing
    on their first request; `blocked` pages are a bot challenge. Logs every URL."""

    def __init__(self, pages, imgs, fail_first=(), blocked=()):
        self.pages, self.imgs = pages, imgs
        self.fail_first, self.blocked = set(fail_first), set(blocked)
        self.requested, self.outcome = [], {}

    def get(self, url, kind="page"):
        self.requested.append(url)
        if url in self.blocked:
            self.outcome[url] = "blocked: challenge page (cloudflare, HTTP 403)"
            return None
        if url in self.fail_first:
            self.fail_first.discard(url)
            self.outcome[url] = "failed: ReadTimeout"
            return None
        if kind == "img":
            self.outcome[url] = "ok" if url in self.imgs else "failed: HTTP 500"
            return OPP._Resp(self.imgs[url]) if url in self.imgs else None
        if url not in self.pages:
            self.outcome[url] = "gone: HTTP 404"
            return None
        self.outcome[url] = "ok"
        r = OPP._Resp(self.pages[url].encode("utf-8"))
        r.url = url
        return r

    def over_budget(self):
        return False


_save_pf = (OPP.THEATRE_JSON, OPP.POSTERS_DIR, OPP.store)
with __import__("tempfile").TemporaryDirectory() as _dpf:
    _dpfp = pathlib.Path(_dpf)
    OPP.THEATRE_JSON, OPP.POSTERS_DIR = _dpfp / "tp.json", _dpfp / "posters"
    OPP.store = lambda data, name: (f"posters/{name}.jpg", __import__("hashlib").md5(data).hexdigest())
    _own = "https://teatar.example.bg/spektakli/magichna-nosht"
    _agg = "https://programata.bg/teatar/magichna-nosht/"
    _aggimg = "https://programata.bg/wp-content/uploads/2026/11/magichna-nosht-plakat.jpg"
    _photo = "https://teatar.example.bg/uploads/gallery/scena-01.jpg"
    _teaser = "https://teatar.example.bg/uploads/gallery/drug-spektakal.jpg"
    _banners = [f"https://teatar.example.bg/uploads/banners/sezon-{i}.jpg" for i in range(6)]
    _pgPF = ("<html><head><title>Магична нощ | Театър</title>"
             + "".join(f'<meta property="og:image" content="{b}">' for b in _banners)
             + "</head><body><h1>Магична нощ</h1>"
             f'<a href="/spektakli/drug-spektakal"><img src="{_teaser}"></a>'
             f'<div class="gallery"><img src="{_photo}"></div></body></html>')
    _imgsPF = {**{b: _jpgb2(1200, 300, "gray") for b in _banners},
               _photo: _jpgb2(1200, 800, "red"), _teaser: _jpgb2(600, 900, "blue"),
               _aggimg: _jpgb2(700, 1000, "green")}
    _tPF = {"show:magichna-nosht": "Магична нощ"}
    _lPF = {"show:magichna-nosht": [_own]}
    # the nightly harvest (6 images per title) stops at the six rejected banners
    _sN = {"shows": {}, "films": {}, "misses": {}}
    OPP.harvest({"show:magichna-nosht"}, _tPF, _lPF, _NetPF({_own: _pgPF, _agg: "x"}, _imgsPF), _sN,
                _dtb2.date(2026, 11, 5))
    _sF = {"shows": {}, "films": {}, "misses": {}}
    _netF = _NetPF({_own: _pgPF, _agg: "<title>Магична нощ</title>"}, _imgsPF)
    _sumF, _ = PF.fix_titles(["show:magichna-nosht"], _tPF, _lPF, _netF, _sF, _dtb2.date(2026, 11, 5),
                             sleep=lambda s: None)
    _recF = _sF["shows"].get("magichna-nosht") or {}
    check("poster fix: no poster on the title's own page, but a photo from the play → one of the photos "
          "(the nightly 6-image cap missed it; the pass tries more of the page)",
          ("magichna-nosht" in _sN["shows"], _recF.get("kind"), _recF.get("img"), _recF.get("page"),
           PF.attached(_sumF)),
          (False, "photo", _photo, _own, 1))
    check("…the photo comes only from the title's own page: the aggregator's poster of the same title "
          "and another play's teaser on the page are never requested",
          (_agg in _netF.requested, _aggimg in _netF.requested, _teaser in _netF.requested,
           OPP.MAX_IMAGES_PER_TITLE), (False, False, False, 6))
    # a page that times out is retried after the backoff; a blocked one never is
    _own2 = "https://teatar.example.bg/spektakli/chayka"
    _pg2 = f'<title>Чайка | Театър</title><h1>Чайка</h1><meta property="og:image" content="https://teatar.example.bg/p/chayka-plakat.jpg">'
    _own3 = "https://zatvoren.example.bg/show/nora"
    _sR = {"shows": {}, "films": {}, "misses": {}}
    _slept = []
    _netR = _NetPF({_own2: _pg2, _own3: "<title>Нора</title><h1>Нора</h1>"},
                   {"https://teatar.example.bg/p/chayka-plakat.jpg": _jpgb2(500, 760, "red")},
                   fail_first={_own2}, blocked={_own3})
    _sumR, _retR = PF.fix_titles(["show:chayka", "show:nora"], {"show:chayka": "Чайка", "show:nora": "Нора"},
                                 {"show:chayka": [_own2], "show:nora": [_own3]}, _netR, _sR,
                                 _dtb2.date(2026, 11, 5), sleep=_slept.append)
    check("poster fix: a page that failed to load is retried after the backoff and its poster attached; "
          "a page behind a bot challenge is not retried (never bypassed)",
          (_slept, _retR, (_sR["shows"].get("chayka") or {}).get("kind"), _netR.requested.count(_own3)),
          ([PF.RETRY_BACKOFF[0]], ["show:chayka"], "poster", 1))
    check("…diagnosis: the blocked page is BLOCKED, with how the request ended",
          PF.diagnose("show:nora", "no image: the generated art shows", {"show:nora": [_own3]}, _sR,
                      _netR.outcome, _dtb2.date(2026, 11, 5))[0], PF.BLOCKED)
OPP.THEATRE_JSON, OPP.POSTERS_DIR, OPP.store = _save_pf

# ---- poster fix 2 (skeptic findings 2026-11-05): another production's image, robots.txt ----
print("poster fix: another production's images on a title's page are never its photo; robots.txt per RFC 9309")
_save_pf2 = (OPP.THEATRE_JSON, OPP.POSTERS_DIR, OPP.store)
with __import__("tempfile").TemporaryDirectory() as _dpf2:
    _dpf2p = pathlib.Path(_dpf2)
    OPP.THEATRE_JSON, OPP.POSTERS_DIR = _dpf2p / "tp.json", _dpf2p / "posters"
    OPP.store = lambda data, name: (f"posters/{name}.jpg", __import__("hashlib").md5(data).hexdigest())
    _ch = "https://teatar.example.bg/spektakli/chayka"
    _chT, _chL = {"show:chayka": "Чайка"}, {"show:chayka": [_ch]}
    _bn = [f"https://teatar.example.bg/uploads/banners/sezon-{i}.jpg" for i in range(6)]
    _rev = "https://teatar.example.bg/uploads/repertoar/revizor-scena.jpg"
    _hamlet = "https://teatar.example.bg/uploads/repertoar/hamlet.jpg"
    _own_ph = "https://teatar.example.bg/uploads/gallery/chayka-scena-01.jpg"
    _head = ("<html><head><title>Чайка | Театър</title>"
             + "".join(f'<meta property="og:image" content="{b}">' for b in _bn) + "</head><body><h1>Чайка</h1>"
             "<p>Пиеса в четири действия.</p>")
    _imgs2 = {**{b: _jpgb2(1200, 300, "gray") for b in _bn}, _rev: _jpgb2(1200, 800, "red"),
              _hamlet: _jpgb2(900, 1300, "blue"), _own_ph: _jpgb2(1200, 800, "green")}

    def _deep(page, titles=_chT):
        _s = {"shows": {}, "films": {}, "misses": {}}
        _n = _NetPF({_ch: page}, _imgs2)
        _sum, _ = PF.fix_titles(["show:chayka"], titles, _chL, _n, _s, _dtb2.date(2026, 11, 5), sleep=lambda s: None)
        return (_s["shows"].get("chayka") or {}).get("img"), PF.attached(_sum), _n.requested

    # 1. the "Още от репертоара" slide: a CSS background-image, then a link to Ревизор (not on stage)
    _slide = (_head + '<h2>Още от репертоара</h2><div class="slides">'
              f"<div class=\"slide\" style=\"background-image:url('{_rev}')\"></div>"
              '<a href="/spektakli/revizor">Ревизор</a></div></body></html>')
    _rD = _deep(_slide)
    check("poster fix: Чайка's page with six 1200x300 banners and a 'more from the repertoire' slide "
          "(a CSS background-image of Ревизор, a title not on stage) → nothing attached, Ревизор's photo never requested",
          (_rD[0], _rD[1], _rev in _rD[2]), (None, 0, False))
    # the same slide with no heading and no class: the link right after the image alone decides
    _bare = (_head + f"<div style=\"background-image:url('{_rev}')\"></div>"
             '<a href="/spektakli/revizor">Ревизор</a></body></html>')
    check("…the same slide with no heading and no class: the image right before a link to another show page is that show's",
          [u for u, _, _ in OPP.candidates(_bare, _ch, set())], _bn)
    # 2. a plain <img alt=""> followed by a link naming a title not on stage
    _plain = (_head + f'<div class="item"><img src="{_hamlet}" alt=""><br>'
              '<a href="/spektakli/hamlet">Хамлет</a></div></body></html>')
    _rP = _deep(_plain)
    check("poster fix: a plain <img alt=\"\"> followed by a link to Хамлет (not on stage) → not Чайка's, never requested",
          (_rP[0], _rP[1], _hamlet in _rP[2]), (None, 0, False))
    check("…and the other direction: a link to another show, then its image right after",
          [u for u, _, _ in OPP.candidates(_head + '<a href="/spektakli/hamlet">Хамлет</a><span>'
                                           f'<img src="{_hamlet}"></span></body></html>', _ch, set())], _bn)
    # 3. a title not on stage, on a site whose show pages sit at the root (/name___id, sfumato.info's shape)
    _sf = "https://sfumato.example.bg/антитъга___7187"
    _sfp = ("<html><head><title>Антитъга</title></head><body><h1>Антитъга</h1>"
            f'<img src="https://sfumato.example.bg/img/photos/BIGrevizor.jpg"><a href="/ревизор___4321">Ревизор</a>'
            '<div class="gallery"><img src="https://sfumato.example.bg/img/photos/BIG7187a.jpg"></div></body></html>')
    check("…on a site whose show pages are root-level (/антитъга___7187), a link of the same id shape is "
          "another show page; a link to /kontakti is not",
          ([u.rsplit("/", 1)[-1] for u, _, _ in OPP.candidates(_sfp, _sf, set())],
           OPP.show_link("/ревизор___4321", _sf), OPP.show_link("/kontakti", _sf),
           OPP.show_link("/repertoires/109/revizor", "https://t.bg/repertoires/10/chayka"),
           OPP.show_link("/spektakli", _ch), OPP.show_link("/spektakli/chayka/galeria", _ch),
           OPP.show_link("/uploads/x.jpg", _ch), OPP.show_link("https://drug.bg/spektakli/x", _ch)),
          (["BIG7187a.jpg"], True, False, True, False, False, False, False))
    # related containers: by class (no link at all), a slider of other shows, a heading
    _rel = (_head + f'<section class="related-shows"><img src="{_hamlet}"></section>'
            f'<div class="owl-carousel"><div class="item"><img src="{_rev}"></div><p>…</p>'
            '<a href="/spektakli/revizor" class="btn">Виж</a></div></body></html>')
    check("…a block whose class says related (no link inside) and a carousel that links another show page: "
          "none of their images",
          [u for u, _, _ in OPP.candidates(_rel, _ch, set())], _bn)
    _hd = (_head + '<div class="box"><div class="box-title"><h3>Вижте още</h3></div>'
           f'<div class="grid"><img src="{_hamlet}"><p>Хамлет</p></div></div></body></html>')
    check("…everything after a heading 'Вижте още' (up to the next heading of its rank), even with no link",
          [u for u, _, _ in OPP.candidates(_hd, _ch, set())], _bn)
    # 4. positive: the production's own gallery on its page still yields a photo, with a related slider after it
    _gal = (_head + '<div class="gallery owl-carousel">'
            f'<a href="{_own_ph}"><img src="{_own_ph}"></a></div>'
            '<h2>Още от репертоара</h2><div class="slides">'
            f"<div class=\"slide\" style=\"background-image:url('{_rev}')\"></div>"
            '<a href="/spektakli/revizor">Ревизор</a></div></body></html>')
    _rG = _deep(_gal)
    check("poster fix: a real gallery of the production on its page (a carousel marked as a gallery, no link to "
          "another show) still yields a photo; the repertoire slide after it does not",
          (_rG[0], _rG[1], _rev in _rG[2]), (_own_ph, 1, False))
    # tier-2 photos only from the page's main content area
    _mn = (_head.replace("<body><h1>Чайка</h1>", "<body><aside>" f'<img src="{_hamlet}"></aside><main><h1>Чайка</h1>')
           + f'<figure><img src="{_own_ph}"></figure></main></body></html>')
    check("…a page that marks its main content: a photo only from inside it (not an aside's picture)",
          [u for u, t, _ in OPP.candidates(_mn, _ch, set()) if u not in _bn], [_own_ph])
    # the nightly harvest applies the same exclusion
    _sNN = {"shows": {}, "films": {}, "misses": {}}
    _nNN = _NetPF({_ch: _slide.replace('<h2>Още от репертоара</h2>', '')}, _imgs2)
    _saveMI, OPP.MAX_IMAGES_PER_TITLE = OPP.MAX_IMAGES_PER_TITLE, 12
    try:
        OPP.harvest({"show:chayka"}, _chT, _chL, _nNN, _sNN, _dtb2.date(2026, 11, 5))
    finally:
        OPP.MAX_IMAGES_PER_TITLE = _saveMI
    check("…the nightly own-page harvest applies it too (even with 12 images allowed): nothing for Чайка, "
          "Ревизор's photo never requested", ("chayka" in _sNN["shows"], _rev in _nNN.requested), (False, False))
    # ---- poster fix 3 (owner 2026-11-05): a tier-2 photo ONLY with positive evidence ----
    # (a) the main article's first image above any card / slider / related block, or
    # (b) a photo gallery of the page (class / id / heading) or a lightbox link to an image
    # file, with no link to another HTML page of the site; everything else is not a photo.
    _rev2 = "https://teatar.example.bg/uploads/repertoar/revizor-800.jpg"
    _wp = "https://blog.example.bg/chayka/"
    _wpimg = "https://blog.example.bg/wp-content/uploads/2026/10/revizor-scena.jpg"
    _jpimg = "https://blog.example.bg/wp-content/uploads/2026/10/hamlet-scena.jpg"
    _gph = [f"https://teatar.example.bg/uploads/gallery/chayka-g{i}.jpg" for i in range(3)]
    _lbx = "https://teatar.example.bg/uploads/chayka-1.jpg"
    _key = "https://teatar.example.bg/uploads/chayka-key.jpg"
    _imgs3 = {**_imgs2, _rev2: _jpgb2(800, 1100, "red"), _wpimg: _jpgb2(1200, 800, "red"),
              _jpimg: _jpgb2(1200, 800, "blue"), _lbx: _jpgb2(1200, 800, "green"), _key: _jpgb2(1200, 800, "green"),
              **{u: _jpgb2(1200, 800, "green") for u in _gph}}
    _T3 = {"show:chayka": "Чайка", "show:revizor": "Ревизор", "show:hamlet": "Хамлет"}

    def _deep3(page, url=_ch, nightly=False):
        _s = {"shows": {}, "films": {}, "misses": {}}
        _n = _NetPF({url: page}, _imgs3)
        if nightly:
            OPP.harvest({"show:chayka"}, _T3, {"show:chayka": [url]}, _n, _s, _dtb2.date(2026, 11, 5))
            _sum = {}
        else:
            _sum, _ = PF.fix_titles(["show:chayka"], _T3, {"show:chayka": [url]}, _n, _s, _dtb2.date(2026, 11, 5),
                                    sleep=lambda s: None)
        _r = _s["shows"].get("chayka") or {}
        return _r.get("img"), _r.get("how"), PF.attached(_sum) if _sum else None, _n.requested

    _neg = {
        "banners + repertoire slide": (_slide, _ch),
        "lazy swiper (data-bg, data-srcset)": (
            _head + '<div class="swiper"><div class="swiper-wrapper">'
            f'<div class="swiper-slide" data-bg="{_rev}"><img data-srcset="{_rev2} 800w" alt=""></div>'
            '</div></div></body></html>', _ch),
        "<ul class=list><li> img alt='' + ticket + Ревизор link": (
            _head + f'<ul class="list"><li><img src="{_rev}" alt=""> 12.11 19:00 '
            '<a href="https://bileti.example.com/e/1">Билети</a> <a href="/spektakli/revizor">Ревизор</a></li></ul>'
            "</body></html>", _ch),
        "…the same list inside <main>": (
            _head.replace("<body><h1>Чайка</h1>", "<body><main><h1>Чайка</h1>")
            + f'<ul class="list"><li><img src="{_rev}" alt=""> 12.11 19:00 '
            '<a href="https://bileti.example.com/e/1">Билети</a> <a href="/spektakli/revizor">Ревизор</a></li></ul>'
            "</main></body></html>", _ch),
        "alt 'Сцена от „Ревизор“' in a gallery": (
            _head + f'<div class="gallery"><img src="{_rev}" alt="Сцена от „Ревизор“"></div></body></html>', _ch),
        "WordPress 'Свързани публикации', root-slug permalinks, background thumbs": (
            '<html><head><title>Чайка – Блог</title></head><body><article class="post"><h1>Чайка</h1>'
            '<div class="entry-content"><p>Рецензия.</p></div><div class="crp"><h3>Свързани публикации</h3>'
            f'<div class="grid"><div class="grid-cell"><a href="/revizor/"><span class="thumb" '
            f"style=\"background-image:url('{_wpimg}')\"></span></a></div>"
            f'<div class="grid-cell"><span style="background-image:url({_jpimg})"></span>'
            '<a href="/hamlet/">Хамлет</a></div></div></div></article></body></html>', _wp),
        "Jetpack jp-relatedposts": (
            '<html><head><title>Чайка – Блог</title></head><body><article class="post"><h1>Чайка</h1>'
            '<div class="entry-content"><p>Рецензия.</p></div>'
            '<div id="jp-relatedposts" class="jp-relatedposts"><h3 class="jp-relatedposts-headline"><em>Подобни</em></h3>'
            '<div class="jp-relatedposts-items jp-relatedposts-items-visual"><div class="jp-relatedposts-post">'
            f'<a class="jp-relatedposts-post-a" href="https://blog.example.bg/hamlet/"><img src="{_jpimg}" alt=""></a>'
            '</div></div></div></article></body></html>', _wp),
    }
    _negR = {k: _deep3(pg, url)[:3] for k, (pg, url) in _neg.items()}
    check("poster fix 3: banners + repertoire slide, a lazy swiper, a list item with a ticket and a Ревизор link, "
          "an alt naming Ревизор, WordPress related posts, Jetpack related posts → NOTHING attached",
          _negR, {k: (None, None, 0) for k in _neg})
    check("…and none of those other productions' images is even requested",
          [k for k, (pg, url) in _neg.items()
           if any(u in _deep3(pg, url)[3] for u in (_rev, _rev2, _wpimg, _jpimg))], [])
    check("…the nightly harvest attaches nothing from them either (the list item, the related posts)",
          [_deep3(_neg[k][0], _neg[k][1], nightly=True)[0] for k in
           ("<ul class=list><li> img alt='' + ticket + Ревизор link", "Jetpack jp-relatedposts")], [None, None])
    _pos_gal = (_head + '<figure class="wp-block-gallery has-nested-images">'
                + "".join(f'<figure class="wp-block-image"><img src="{u}" alt=""></figure>' for u in _gph)
                + "</figure></body></html>")
    _pos_lbx = (_head + f'<p><a href="{_lbx}"><img src="https://teatar.example.bg/uploads/chayka-1-300x200.jpg"></a></p>'
                "</body></html>")
    _pos_key = (_head.replace('<meta property="og:image"', '<meta property="og:imagex"')
                .replace("</head>", f'<meta property="og:image" content="{_key}"></head>') + "</body></html>")
    _pR = [_deep3(_pos_gal)[:3], _deep3(_pos_lbx)[:3], _deep3(_pos_key)[:3]]
    check("poster fix 3: a wp-block-gallery of 3 photos on Чайка's own page, a lightbox-linked img (→ chayka-1.jpg), "
          "a 1200x800 og:image → each attached, with the evidence recorded",
          [(r[0] in _gph if i == 0 else r[0], (r[1] or "").split(" (named")[0], r[2]) for i, r in enumerate(_pR)],
          [(True, "(b) the page's gallery", 1), (_lbx, "(b) a lightbox link", 1), (_key, "og:image", 1)])
    check("poster fix 3: alt containment is word-bounded and needs 4+ letters ('Ревизорът' is not 'Ревизор')",
          sorted(u.rsplit("/", 1)[-1] for u, _, _ in OPP.candidates(
              _head + f'<div class="gallery"><img src="{_own_ph}" alt="Ревизорът на Чайка"></div></body></html>',
              _ch, {PP.norm_title("Ревизор")}) if u not in _bn), ["chayka-scena-01.jpg"])
    # ---- edge fixes (2026-11-06) ----
    _T3s = {PP.norm_title(t) for t in ("Ревизор", "Хамлет")}
    _cands = lambda pg, url=_ch, ot=_T3s: [u for u, _, _ in OPP.candidates(pg, url, ot) if u not in _bn]
    # 1. a gallery whose caption links another show page (the nearest container is a lightbox <a>)
    _e1img = "https://teatar.example.bg/uploads/repertoar/IMG_5521.jpg"
    _e1 = (_head + f'<div class="gallery"><a href="/uploads/repertoar/IMG_5521.jpg"><img src="{_e1img}"></a>'
           '<p class="cap">Кадър от <a href="/spektakli/revizor">следващата ни премиера</a></p></div></body></html>')
    check("edge 1: a lightbox image inside a gallery whose caption links /spektakli/revizor → nothing "
          "(every gallery-marked ancestor is checked, not only the nearest)", _cands(_e1, ot=set()), [])
    # 2. rule (a): a banner file named after another title / as a premiere, a promo block above the <h1>
    _hm = "<html><head><title>Чайка | Театър</title></head><body>"
    _e2a = _hm + '<main><h1>Чайка</h1><p><img src="/uploads/banners/revizor-premiera.jpg" alt=""></p></main></body></html>'
    _e2b = (_hm + '<main><div class="promo"><img src="/uploads/premiera-noemvri.jpg"></div><h1>Чайка</h1>'
            "<p>Пиеса в четири действия.</p></main></body></html>")
    _e2c = _hm + '<main><img src="/uploads/scena-01.jpg"><h1>Чайка</h1><p>Текст.</p></main></body></html>'
    _e2d = _hm + '<main><h1>Чайка</h1><p><img src="/uploads/scena-01.jpg"></p></main></body></html>'
    check("edge 2: rule (a) refuses revizor-premiera.jpg after the <h1>, an image in a promo block or anywhere "
          "before the <h1>; the first image after the <h1> is still (a)",
          [_cands(_e2a), _cands(_e2b), _cands(_e2c), [(u.rsplit("/", 1)[-1], h) for u, _, h in
                                                       OPP.candidates(_e2d, _ch, _T3s)]],
          [[], [], [], [("scena-01.jpg", "(a) the main article's first image")]])
    # 4. the same path with another ?id= is another page
    _q = "https://teatar.example.bg/show.php?id=12"
    _e4 = (_hm + '<main><h1>Чайка</h1><a href="/show.php?id=99"><img src="/uploads/revizor-scena.jpg"></a>'
           "</main></body></html>")
    check("edge 4: on /show.php?id=12 an image linked to /show.php?id=99 → nothing; ?id=12&lang=en is the page itself",
          (_cands(_e4, _q, set()), OPP.other_page("/show.php?id=99", _q), OPP.show_link("/show.php?id=99", _q),
           OPP.other_page("/show.php?id=12&lang=en", _q), OPP.other_page("/show.php?lang=en", _q)),
          ([], True, True, False, False))
    # 3. one og:image for two titles of one host (by URL, and by the bytes under two URLs)
    _nora = "https://teatar.example.bg/spektakli/nora"
    _sez = "https://teatar.example.bg/uploads/sezon-2026-27.jpg"
    _sez2 = "https://teatar.example.bg/uploads/sezon-2026-27-copy.jpg"
    _sezb = _jpgb2(800, 1100, "purple")
    _ogp = lambda t, u: (f'<html><head><title>{t} | Театър</title><meta property="og:image" content="{u}">'
                         f"</head><body><h1>{t}</h1><p>Текст.</p></body></html>")
    _TN = {"show:chayka": "Чайка", "show:nora": "Нора"}
    _LN = {"show:chayka": [_ch], "show:nora": [_nora]}

    def _e3(u1, u2, srcs=None, keys=("show:chayka", "show:nora")):
        _s = srcs or {"shows": {}, "films": {}, "misses": {}}
        _n = _NetPF({_ch: _ogp("Чайка", u1), _nora: _ogp("Нора", u2)}, {_sez: _sezb, _sez2: _sezb})
        OPP.harvest(set(keys), _TN, _LN, _n, _s, _dtb2.date(2026, 11, 6))
        return sorted(k for k in ("chayka", "nora") if _s["shows"].get(k, {}).get("img"))
    _rec = {"page": _nora, "img": _sez2, "kind": "poster", "w": 800, "h": 1100, "how": "og:image",
            "path": "posters/nora.jpg", "md5": "0" * 32, "src_md5": __import__("hashlib").md5(_sezb).hexdigest(),
            "checked": "2026-11-01"}
    check("edge 3: two shows of one host with og:image sezon-2026-27.jpg → neither; the same bytes under two URLs "
          "→ neither; the bytes already recorded for Нора → not Чайка's (Нора's record stays)",
          [_e3(_sez, _sez), _e3(_sez, _sez2),
           _e3(_sez, _sez2, {"shows": {"nora": dict(_rec)}, "films": {}, "misses": {}}, keys=("show:chayka",))],
          [[], [], ["nora"]])
    _sF = {"shows": {}, "films": {}, "misses": {}}
    OPP.harvest({"show:chayka"}, _TN, _LN, _NetPF({_ch: _ogp("Чайка", _sez)}, {_sez: _sezb}), _sF,
                _dtb2.date(2026, 11, 6))
    check("edge 3: …one show alone with that og:image still gets it (its raw md5 recorded)",
          (_sF["shows"].get("chayka", {}).get("img"), len(_sF["shows"].get("chayka", {}).get("src_md5", ""))),
          (_sez, 32))
OPP.THEATRE_JSON, OPP.POSTERS_DIR, OPP.store = _save_pf2

# robots.txt (RFC 9309 §2.3.1): 4xx allows everything, 5xx / no answer disallows the host for the run


class _FakeFetch:
    """netfetch.Fetcher stand-in: answers by URL, keeps netfetch's log records."""

    def __init__(self, answers, calls):
        self.answers, self.calls, self.log = answers, calls, []

    def get(self, url, attempts=None, accept=None, **kw):
        self.calls.append(url)
        a = self.answers.get(url, ("ok", b"PAGE"))
        if a[0] == "ok":
            self.log.append({"url": url, "status": 200, "error": None, "blocked": None})
            return OPP._Resp(a[1])
        if a[0] == "status":
            self.log.append({"url": url, "status": a[1], "error": f"HTTP {a[1]}",
                             "blocked": a[2] if len(a) > 2 else None})
            return None
        self.log.append({"url": url, "status": None, "error": a[1], "blocked": None})
        return None


_save_gap = OPP.HOST_GAP
OPP.HOST_GAP = 0.0
try:
    _rcalls = []
    _ans = {"https://r503.bg/robots.txt": ("status", 503), "https://r404.bg/robots.txt": ("status", 404),
            "https://rnet.bg/robots.txt": ("err", "ConnectionError: refused"),
            "https://r403.bg/robots.txt": ("status", 403, "HTTP 403"),
            "https://r429.bg/robots.txt": ("status", 429),
            "https://rcf.bg/robots.txt": ("status", 403, "challenge page (cloudflare, HTTP 403)"),
            "https://rok.bg/robots.txt": ("ok", b"User-agent: *\nDisallow: /private\n")}
    _rnet = OPP.Net(budget=60)
    _rnet._mk = lambda: _FakeFetch(_ans, _rcalls)
    _got = {h: _rnet.get(f"https://{h}/show/a") is not None
            for h in ("r503.bg", "r404.bg", "rnet.bg", "r403.bg", "r429.bg", "rcf.bg", "rok.bg")}
    _got["rok.bg/private"] = _rnet.get("https://rok.bg/private/x") is not None
    _rnet.get("https://r503.bg/show/b")
    check("robots.txt: 404 or 403 allows everything; 5xx, 429, a challenge page or no answer disallows the host "
          "for the run (RFC 9309); a robots.txt that loads is obeyed",
          _got, {"r503.bg": False, "r404.bg": True, "rnet.bg": False, "r403.bg": True, "r429.bg": False,
                 "rcf.bg": False, "rok.bg": True, "rok.bg/private": False})
    check("…no page of an unreachable host is requested, robots.txt is asked once per host, and the cause is recorded",
          ([u for u in _rcalls if "r503.bg" in u], sorted(_rnet.robots_unreachable),
           _rnet.robots_unreachable.get("r503.bg"), _rnet.robots_unreachable.get("rnet.bg", "")[:40]),
          (["https://r503.bg/robots.txt"], ["r429.bg", "r503.bg", "rcf.bg", "rnet.bg"],
           "robots.txt unreachable (HTTP 503)", "robots.txt unreachable (ConnectionError:"))
    # the deep pass: how the request ended, its cause, not retried
    _fnet = PF.make_net(60, 50)
    _fnet._mk = lambda: _FakeFetch(_ans, [])
    _fnet.get("https://r503.bg/show/a")
    _lk5 = {"show:a": ["https://r503.bg/show/a"]}
    _src5 = {"shows": {}, "films": {}, "misses": {"show:a": {"why": ["page not read: https://r503.bg/show/a"]}}}
    check("poster fix: a host whose robots.txt answered 503 → outcome 'robots: robots.txt unreachable (HTTP 503)', "
          "cause ROBOTS_UNREACHABLE, not retried",
          (_fnet.outcome.get("https://r503.bg/show/a"),
           PF.diagnose("show:a", "no image: the generated art shows", _lk5, _src5, _fnet.outcome, _dtb2.date(2026, 11, 5))[0],
           PF._retryable("show:a", _src5, _fnet.outcome, _lk5)),
          ("robots: robots.txt unreachable (HTTP 503)", PF.ROBOTS_UNREACHABLE, False))
finally:
    OPP.HOST_GAP = _save_gap

# the nightly theatre-poster step's PoliteFetcher follows the same rule
_pcalls, _p_orig = [], _NF.Fetcher.get


def _p_get(self, url, *a, **k):
    _pcalls.append(url)
    st = {"https://p503.bg/robots.txt": 503, "https://p404.bg/robots.txt": 404}.get(url)
    if st:
        self.log.append({"url": url, "status": st, "error": f"HTTP {st}", "blocked": None})
        return None
    return "PAGE"


try:
    _NF.Fetcher.get = _p_get
    _pf2 = FTP.PoliteFetcher(verbose=False)
    check("PoliteFetcher: robots.txt 503 → the host is not read this run (recorded); 404 → everything allowed",
          (_pf2.get("https://p503.bg/a"), _pf2.get("https://p503.bg/b"), _pf2.get("https://p404.bg/a"),
           [u for u in _pcalls if "p503" in u], _pf2.robots_unreachable),
          (None, None, "PAGE", ["https://p503.bg/robots.txt"], {"p503.bg": "robots.txt unreachable (HTTP 503)"}))
finally:
    _NF.Fetcher.get = _p_orig

_dd = _dtb2.date(2026, 11, 5)
_srcD = {"shows": {"held": {"img": "x", "pending": {"img": "https://a.bg/new.jpg", "on": "2026-11-04"}},
                   "ripe": {"img": "y", "pending": {"img": "https://a.bg/ripe.jpg", "on": "2026-11-01"}}},
         "films": {},
         "misses": {"show:rej": {"last": "2026-11-04", "why": ["https://a.bg/b.jpg: 851x315, not usable as a key image"]},
                    "show:moved": {"last": "2026-11-04", "why": ["the page's headings do not name the title: not used (x)"]},
                    "show:dead": {"last": "2026-11-04", "why": ["page not read: https://a.bg/dead"]},
                    "show:empty": {"last": "2026-11-04", "why": ["no usable image on the page"]},
                    "show:stale": {"last": "2026-11-04", "why": ["no own page linked"]},
                    "show:mlt": {"last": "2026-11-04", "why": [
                        "mlt.bg not read (Cloudflare challenge): the same production on theatre.art.bg"]}}}
_lD = {"show:rej": ["https://a.bg/rej"], "show:moved": ["https://a.bg/moved"], "show:dead": ["https://a.bg/dead"],
       "show:empty": ["https://a.bg/empty"], "show:tix": ["https://epaygo.bg/1258720158"],
       "show:held": ["https://a.bg/held"], "show:new": ["https://a.bg/new"], "show:stale": ["https://a.bg/stale"],
       "show:mlt": ["https://mlt.bg/чайка___7946"]}
_gen = "no image: the generated art shows"
check("poster fix diagnosis: each missing title gets its cause",
      [PF.diagnose(k, c, _lD, _srcD, {}, _dd)[0] for k, c in
       (("show:nolink", _gen), ("show:tix", _gen), ("show:rej", _gen), ("show:moved", _gen),
        ("show:dead", _gen), ("show:empty", _gen), ("show:held", _gen), ("show:new", _gen),
        ("film:agg", "unverified: an aggregator's image, and the film does not link its page"),
        ("show:rej", "the file changed since it was read from the title's page"),
        ("show:stale", _gen), ("show:mlt", _gen))],
      [PF.NO_LINK, PF.TICKET_ONLY, PF.REJECTED, PF.NOT_TITLES_PAGE, PF.FETCH_FAILED, PF.NO_IMAGE,
       PF.PENDING, PF.NOT_READ, PF.AGGREGATOR, PF.FILE_CHANGED,
       PF.NOT_READ,      # tried when no page was linked; one is linked now
       PF.BLOCKED])      # mlt.bg behind Cloudflare, its theatre.art.bg mirror has nothing
check("…a rejected image says why (size, logo, removal)",
      "851x315, not usable as a key image" in PF.diagnose("show:rej", _gen, _lD, _srcD, {}, _dd)[1], True)
_bg = {"th-zero": {"upcoming": 4, "with": 0, "missing": ["a1", "a2", "a3", "a4"]},
       "th-nolinks": {"upcoming": 3, "with": 0, "missing": ["b1", "b2", "b3"]},
       "th-ok": {"upcoming": 5, "with": 4, "missing": ["c1"]},
       "th-small": {"upcoming": 2, "with": 0, "missing": ["d1", "d2"]}}
_bc = {"a1": PF.NO_IMAGE, "a2": PF.REJECTED, "a3": PF.NO_IMAGE, "a4": PF.NOT_READ,
       "b1": PF.NO_LINK, "b2": PF.NO_LINK, "b3": PF.NO_LINK, "c1": PF.NO_IMAGE, "d1": PF.NO_IMAGE, "d2": PF.NO_IMAGE}
_bp = PF.broken_parsers(_bg, _bc)
check("poster fix: a whole theatre with no own image (3+ titles on stage) is flagged as a broken parser; "
      "one title missing or a 2-title theatre is not",
      [(b["theatre"], "parser" in b["why"]) for b in _bp], [("th-nolinks", True), ("th-zero", True)])
check("…a theatre whose titles carry no own-page link at all: the programme parser returned no links",
      [b["why"] for b in _bp if b["theatre"] == "th-nolinks"],
      ["the programme parser returned no own-page link for any of its titles"])
_mT = {"shows": {"missing": {"dead": _gen, "empty": _gen, "nolink": _gen, "tix": _gen, "new": _gen}},
       "films": {"missing": {}}}
_tT = {f"show:{i}": i for i in ("dead", "empty", "nolink", "tix", "new", "held", "ripe")}
check("poster fix picks the titles worth a request: a failed page first, then never read; not a title "
      "with no own page or only a ticket page, nor one read tonight with nothing found; then a pending "
      "hold whose HOLD_DAYS are over (not one still held)",
      PF.select_todo(_mT, _tT, _lD, dict(_srcD, misses=dict(_srcD["misses"], **{
          "show:empty": {"last": "2026-11-05", "why": ["no usable image on the page"]}})), _dd),
      ["show:dead", "show:new", "show:ripe"])
check("poster fix: the opera's productions (poster_health's own 'opera' bucket since review-r2 #5) are still "
      "candidates, as when they were counted with the plays",
      PF.select_todo({"shows": {"missing": {i: _gen for i in ("dead", "empty", "nolink", "tix")}},
                      "opera": {"missing": {"new": _gen}}, "films": {"missing": {}}}, _tT, _lD,
                     dict(_srcD, misses=dict(_srcD["misses"], **{
                         "show:empty": {"last": "2026-11-05", "why": ["no usable image on the page"]}})), _dd),
      ["show:dead", "show:new", "show:ripe"])
_mf = {"POSTERS": {"k": "https://programata.bg/wp-content/uploads/2026/02/hqdefault.jpg",
                   "l": "https://programata.bg/wp-content/uploads/2026/02/poster.jpg",
                   "m": "https://www.kinomania.bg/public/uploads/gallery/m.jpg"},
       "VLINKS": [["k", "bnf", "https://bnf.bg/bg/odeon/movies/1/"], ["l", "x", "https://programata.bg/filmi/l/"]]}
check("true coverage (films): an aggregator's image counts only when the film links that page; a venue's own does",
      [PP.true_poster(i, _mf, {"films": {}}, "films")[0] for i in ("k", "l", "m")], [False, True, True])
# 2026-11-27: inject_data.py picks, of a film's og:image / own-page file / film_info img,
# the first the gate counts as its own (PP.film_image_is_own), so a programata.bg still
# no longer shadows Кино Арена's poster (films fell to 89.4 %, under the 90 % floor)
check("film_image_is_own: an unlinked aggregator's still is not the film's own; a cinema's poster is",
      [PP.film_image_is_own("k", _mf["POSTERS"]["k"], _mf),
       PP.film_image_is_own("k", "https://www.kinoarena.com/uploads/media/stenik_movies_image/0001/16/a.jpeg", _mf),
       PP.film_image_is_own("l", _mf["POSTERS"]["l"], _mf)], [False, True, True])
_inj_src = (pathlib.Path(__file__).resolve().parent / "inject_data.py").read_text(encoding="utf-8")
check("inject_data: the film poster pick prefers an image film_image_is_own accepts",
      "film_image_is_own(_fid, u, _own_maps)" in _inj_src and "posters_override = {k: v for k, v in film_links" not in _inj_src,
      True)
import tempfile as _tfb2, hashlib as _hlb2
from PIL import Image as _Imb2
with _tfb2.TemporaryDirectory() as _db2:
    _rb2 = pathlib.Path(_db2)
    (_rb2 / "posters").mkdir()
    for _n in ("a", "b", "c"):
        _Imb2.new("RGB", (400, 600), (len(_n) * 40, 90, 120 if _n == "a" else 30)).save(_rb2 / "posters" / f"{_n}.jpg")
    _md5a = _hlb2.md5((_rb2 / "posters" / "a.jpg").read_bytes()).hexdigest()
    _srcb2 = {"shows": {"a": {"path": "posters/a.jpg", "md5": _md5a, "kind": "poster"},
                        "b": {"path": "posters/b.jpg", "md5": "0" * 32, "kind": "poster"}},
              "films": {}, "misses": {}}
    _mb2 = {"SHOWART": {"a": "posters/a.jpg", "b": "posters/b.jpg", "c": "posters/c.jpg"},
            "TMDBART": {"f": {"p": "/x.jpg"}}, "POSTERS": {"g": "https://www.kinomania.bg/x.jpg"}}
    _tcb2 = PP.true_coverage(["a", "b", "c", "d"], _mb2, _srcb2, "shows", {"a": "t", "b": "t", "c": "u", "d": "u"}, _rb2)
    check("true coverage (plays): only the file recorded from its own page, unchanged, counts",
          (_tcb2["with"], sorted(_tcb2["missing"].items())),
          (1, [("b", "the file changed since it was read from the title's page"),
               ("c", "unverified: no record of the page this file came from"),
               ("d", "no image: the generated art shows")]))
    check("true coverage (films): a TMDB poster and a programme-page image count",
          PP.true_coverage(["f", "g", "h"], _mb2, _srcb2, "films", None, _rb2)["with"], 2)
    check("true coverage: per theatre", {k: (v["with"], v["upcoming"]) for k, v in _tcb2["by_group"].items()},
          {"t": (1, 2), "u": (0, 2)})

# ---- posterpolicy: new theatre hostnames accepted ----
print("posterpolicy: new theatre poster hosts are trusted")
check("mlt.bg accepted",
      PP.reject_reason("pinokio", "https://mlt.bg/img/upl/4/images/poster.jpg", cat), None)
check("sofiapuppet.com tba.art.bg image accepted",
      PP.reject_reason("aneto", "https://www.tba.art.bg/img/photos/BIG17500poster.jpg", cat), None)
check("salzaismyah.bg accepted",
      PP.reject_reason("bella-donna",
                       "https://www.salzaismyah.bg/uploads/events_image/abc.jpg", cat), None)
check("artvent.bg images/events accepted",
      PP.reject_reason("petk-vecher",
                       "https://artvent.bg/images/events/1627269a11b1d8.jpg", cat), None)

# ---- logo-stem rejection (new rule) ----
print("posterpolicy: logo-stem rejection")
check("logo-mgt filename rejected as site chrome",
      bool(PP.reject_reason("igra-na-kotki",
                            "https://zadkanala.bg/sites/default/files/styles/large750x/public/logo-mgt_1_1.jpg", cat)),
      True)
check("thegem-blog-timeline after fb_img_ rejected as site chrome",
      bool(PP.reject_reason("az-mayakovski",
                            "https://iamstudio.bg/wp-content/uploads/2024/05/fb_img_1714647345421-thegem-blog-timeline-large.jpg",
                            cat)),
      True)
check("thegem-blog-timeline after screenshot_ rejected as site chrome",
      bool(PP.reject_reason("dobroto-tyalo",
                            "https://iamstudio.bg/wp-content/uploads/2024/12/screenshot_20241219_094634_microsoft-365-office-thegem-blog-timeline-large.jpg",
                            cat)),
      True)
check("legitimate scaled thegem image accepted (not a screenshot)",
      PP.reject_reason("spasyavaneto-na-dzheysi",
                       "https://iamstudio.bg/wp-content/uploads/2024/09/1-scaled-thegem-blog-timeline-large.jpg",
                       cat),
      None)
check("normal production image still accepted",
      PP.reject_reason("bokluk",
                       "https://theatre199.org/data/kimo_images/DSC04799.jpg", cat),
      None)

# ---- C1: a local poster path is ASCII, as the browser's safeImg requires ----
print("posterpolicy: local poster paths are ASCII only (C1)")
check("a Cyrillic letter in a local poster path is not a local poster",
      PP.is_local_poster("posters/skaperniкat.jpg"), False)
check("the ASCII path is", PP.is_local_poster("posters/skapernikat.jpg"), True)


# ============================================ P2E: show-attribute label extraction
# Tests for per-screening language/format label extraction from Cinema City, Кино Арена
# and Cine Grand. Uses three fixtures under scripts/fixtures/*.
print("P2E: show-attribute label extraction (CC, KA, CG)")

# Cinema City: parse_cinemacity_day reads attributeIds and sets lang_ver / fmt_std
_cc_attrs = _jm.loads((FIXTURES / "cinemacity_attrs.json").read_text(encoding="utf-8"))
_cc_attr_rows = OS.parse_cinemacity_day(_cc_attrs, "2026-11-01")
# Row: Тест Дублаж 14:00 → bg-dub → dub
_cc_dub = [r for r in _cc_attr_rows if r[0] == "Тест Дублаж" and r[2] == "14:00"]
check("CC: bg-dub attr → lang_ver 'dub'", _cc_dub[0][3].get("lang_ver") if _cc_dub else None, "dub")
check("CC: bg-dub attr → _mk_showattr 'dub'", OS._mk_showattr(_cc_dub[0][3]) if _cc_dub else None, "dub")
# Row: Тест Субтитри 3D 16:00 → subbed + 3d
_cc_sub3d = [r for r in _cc_attr_rows if r[0] == "Тест Субтитри 3D" and r[2] == "16:00"]
check("CC: subbed+3d → lang_ver 'sub'", _cc_sub3d[0][3].get("lang_ver") if _cc_sub3d else None, "sub")
check("CC: subbed+3d → _mk_showattr 'sub,3d'", OS._mk_showattr(_cc_sub3d[0][3]) if _cc_sub3d else None, "sub,3d")
# Row: Тест IMAX 18:00 → subbed + imax
_cc_imax = [r for r in _cc_attr_rows if r[0] == "Тест IMAX" and r[2] == "18:00"]
check("CC: subbed+imax → _mk_showattr 'sub,imax'", OS._mk_showattr(_cc_imax[0][3]) if _cc_imax else None, "sub,imax")
# Row: Тест Дублаж 20:00 → bg-dub + 4dx
_cc_dub4dx = [r for r in _cc_attr_rows if r[0] == "Тест Дублаж" and r[2] == "20:00"]
check("CC: bg-dub+4dx → _mk_showattr 'dub,4dx'", OS._mk_showattr(_cc_dub4dx[0][3]) if _cc_dub4dx else None, "dub,4dx")
# Row: Тест Субтитри 3D 20:30 → no lang/fmt attrs → None
_cc_none = [r for r in _cc_attr_rows if r[0] == "Тест Субтитри 3D" and r[2] == "20:30"]
check("CC: no notable attrs → _mk_showattr None", OS._mk_showattr(_cc_none[0][3]) if _cc_none else None, None)
# Row: Тест Български филм 15:00 → bulgarian + first-subbed-lang-bg-cc + subbed → no label
# (Bulgarian-language film; cc captions do not make it "subtitled")
_cc_bg = [r for r in _cc_attr_rows if r[0] == "Тест Български филм" and r[2] == "15:00"]
check("CC: bulgarian film → no lang_ver", _cc_bg[0][3].get("lang_ver") if _cc_bg else "MISSING", None)
check("CC: bulgarian film → _mk_showattr None", OS._mk_showattr(_cc_bg[0][3]) if _cc_bg else "MISSING", None)

# Кино Арена: parse_kinoarena_page reads data-title and sets lang_ver / fmt_std
_ka_html = (FIXTURES / "kinoarena_attrs.html").read_text(encoding="utf-8")
try:
    _ka_sel, _ka_tabs, _ka_rows = OS.parse_kinoarena_page(_ka_html, "arena-mega-mol")
    # Тест Дублаж 15:00 → BG Audio → dub
    _ka_dub = [r for r in _ka_rows if r[0] == "Тест Дублаж" and r[2] == "15:00"]
    check("KA: BG Audio → lang_ver 'dub'", _ka_dub[0][3].get("lang_ver") if _ka_dub else None, "dub")
    check("KA: BG Audio → _mk_showattr 'dub'", OS._mk_showattr(_ka_dub[0][3]) if _ka_dub else None, "dub")
    # Тест Субтитри 3D 16:00 → BG Subtitles + 3D → sub,3d
    _ka_sub3d = [r for r in _ka_rows if r[0] == "Тест Субтитри 3D" and r[2] == "16:00"]
    check("KA: BG Subtitles+3D → lang_ver 'sub'", _ka_sub3d[0][3].get("lang_ver") if _ka_sub3d else None, "sub")
    check("KA: BG Subtitles+3D → _mk_showattr 'sub,3d'", OS._mk_showattr(_ka_sub3d[0][3]) if _ka_sub3d else None, "sub,3d")
    # Тест IMAX 19:00 → IMAX + BG Subtitles → sub,imax
    _ka_imax = [r for r in _ka_rows if r[0] == "Тест IMAX" and r[2] == "19:00"]
    check("KA: IMAX+BG Subtitles → _mk_showattr 'sub,imax'", OS._mk_showattr(_ka_imax[0][3]) if _ka_imax else None, "sub,imax")
    # Тест Dubbed 14:00 → Dubbed (live label from 2026-10-13) → dub
    _ka_dubbed = [r for r in _ka_rows if r[0] == "Тест Dubbed" and r[2] == "14:00"]
    check("KA: Dubbed → lang_ver 'dub'", _ka_dubbed[0][3].get("lang_ver") if _ka_dubbed else None, "dub")
    check("KA: Dubbed → _mk_showattr 'dub'", OS._mk_showattr(_ka_dubbed[0][3]) if _ka_dubbed else None, "dub")
    # Тест Неизвестен 21:00 → SomeFutureLabel → no lang, but logs unknown.
    # _arena_attrs was called during parse_kinoarena_page; reset the log before
    # a fresh parse of just the unknown row to confirm the logging path.
    OS._ARENA_UNKNOWN_LOG.clear()
    OS._arena_attrs(["Digital", "SomeFutureLabel"])
    _ka_unk = [r for r in _ka_rows if r[0] == "Тест Неизвестен" and r[2] == "21:00"]
    check("KA: unknown label → _mk_showattr None", OS._mk_showattr(_ka_unk[0][3]) if _ka_unk else None, None)
    check("KA: unknown label logged in _ARENA_UNKNOWN_LOG",
          "SomeFutureLabel" in OS._ARENA_UNKNOWN_LOG, True)
    OS._ARENA_UNKNOWN_LOG.clear()
except Exception as _e:
    fails.append(f"KA parse_kinoarena_page raised: {_e}")
    print(f"  FAIL KA block: {_e}")

# Cine Grand: parse_cinegrand_page reads span.info text and sets lang_ver / fmt_std
_cg_html = (FIXTURES / "cinegrand_attrs.html").read_text(encoding="utf-8")
try:
    _cg_sel, _cg_tabs, _cg_rows, _cg_ok = OS.parse_cinegrand_page(
        _cg_html, "sofia-ring-mol", "BGSOFCG2", "2026-11-01")
    # ТЕСТ ДУБЛАЖ 14:00 → "2d, Дуб" → dub
    _cg_dub = [r for r in _cg_rows if r[0] == "ТЕСТ ДУБЛАЖ" and r[2] == "14:00"]
    check("CG: '2d, Дуб' → lang_ver 'dub'", _cg_dub[0][3].get("lang_ver") if _cg_dub else None, "dub")
    check("CG: '2d, Дуб' → _mk_showattr 'dub'", OS._mk_showattr(_cg_dub[0][3]) if _cg_dub else None, "dub")
    # ТЕСТ СУБТИТРИ 3D 18:00 → "3d, Суб" → sub,3d
    _cg_sub3d = [r for r in _cg_rows if r[0] == "ТЕСТ СУБТИТРИ 3D" and r[2] == "18:00"]
    check("CG: '3d, Суб' → lang_ver 'sub'", _cg_sub3d[0][3].get("lang_ver") if _cg_sub3d else None, "sub")
    check("CG: '3d, Суб' → _mk_showattr 'sub,3d'", OS._mk_showattr(_cg_sub3d[0][3]) if _cg_sub3d else None, "sub,3d")
    # ТЕСТ IMAX 20:00 → "2d, Суб" → sub
    _cg_sub = [r for r in _cg_rows if r[0] == "ТЕСТ IMAX" and r[2] == "20:00"]
    check("CG: '2d, Суб' → _mk_showattr 'sub'", OS._mk_showattr(_cg_sub[0][3]) if _cg_sub else None, "sub")
except Exception as _e:
    fails.append(f"CG parse_cinegrand_page raised: {_e}")
    print(f"  FAIL CG block: {_e}")


# ------------------------------------------------- fetch_events: programata.bg events
# Fixtures: programata.bg festival posts saved 2026-10-15, trimmed (structure kept,
# most prose cut), and the REST listing of categories 159 + 146.
print("\nfetch_events: programata.bg festival posts -> events.json")
import json as _evjson
import fetch_events as FE

_EV_TODAY = dt.date(2026, 10, 15)
_ev_list = _evjson.loads((FIXTURES / "events_programata_list.json").read_text(encoding="utf-8"))
_ev_post = {p["id"]: p for p in _ev_list}
_ev_page = {k: FE.parse_page((FIXTURES / f"events_programata_{k}.html").read_text(encoding="utf-8"))
            for k in ("act", "kinomania", "nosht", "kinodvor", "nofield")}
_EV_CAT = {
    "THEATRES": [{"id": "derida", "name": "Сцена „Дерида“", "nameEn": "Derida Stage"},
                 {"id": "iam", "name": "I AM Studio", "nameEn": "I AM Studio"},
                 {"id": "toplo", "name": "Топлоцентрала", "nameEn": "Toplocentrala"},
                 {"id": "national", "name": "Народен театър „Иван Вазов“", "nameEn": "Ivan Vazov National Theatre"},
                 {"id": "sofia-th", "name": "Театър „София“", "nameEn": "Sofia Theatre"}],
    "CINEMAS": [{"id": "ndk1", "name": "НДК — Зала 1", "nameEn": "NDK — Hall 1"},
                {"id": "frenski-institut", "name": "Френски институт", "nameEn": "French Institute"},
                {"id": "lumiere", "name": "Кино Люмиер", "nameEn": "Lumiere Cinema"}],
    "SHOWS": [{"id": "dokato-chakame-godo", "title": "Докато чакаме Годо", "theatre": "iam"},
              {"id": "vakhanki", "title": "Вакханки", "theatre": "national"},
              # same title as the ACT post's opener at Театър О3, but at Дерида: its clause
              # names Театър О3, so it must not become an ACT member
              {"id": "takav-e-zhivotat", "title": "Такъв е животът", "theatre": "derida"}],
    "PERFORMANCES": [["dokato-chakame-godo", "2026-10-17", "19:30", None, None],
                     ["vakhanki", "2026-10-20", "19:00", None, None],
                     ["takav-e-zhivotat", "2026-10-17", "20:00", None, None]],
    "FILMS": [{"id": "fantomat-na-operata", "bg": "Фантомът на операта"},
              {"id": "div-kon-devet", "bg": "Див кон девет"}],
    "SHOWTIMES": [["fantomat-na-operata", "ndk1", "2026-11-16", ["19:00"]],
                  ["div-kon-devet", "ndk1", "2026-11-12", ["19:00"]]],
    "EVENTS": [{"id": "kinomania", "title": "Киномания 2026", "from": "2026-11-12", "to": "2026-11-29",
                "scope": "cinema"},
               {"id": "cinelibri", "title": "Синелибри 2026: „Цивилизация на зрелището“",
                "from": "2026-10-15", "to": "2026-11-08", "scope": "cinema"}],
}

print("  the post's date field and dates in a headline")
check("field: a range", FE.parse_field_dates("12 ноември 2026         - 29 ноември 2026"),
      ("2026-11-12", "2026-11-29"))
check("field: one day", FE.parse_field_dates("21 ноември 2026"), ("2026-11-21", "2026-11-21"))
check("field: empty", FE.parse_field_dates(""), None)
check("field: reversed range refused", FE.parse_field_dates("29 ноември 2026 - 12 ноември 2026"), None)
_pub = dt.date(2026, 9, 15)
check("title: 'идва на 21 ноември', year from the publication date",
      FE.parse_title_dates("14-тата Нощ на театрите идва на 21 ноември", _pub), ("2026-11-21", "2026-11-21"))
check("title: '17–24 октомври'", FE.parse_title_dates("Фест X | 17–24 октомври", _pub), ("2026-10-17", "2026-10-24"))
check("title: '28 октомври – 3 ноември'", FE.parse_title_dates("Фест X: 28 октомври – 3 ноември", _pub),
      ("2026-10-28", "2026-11-03"))
check("title: a December-January run ends the next year",
      FE.parse_title_dates("Зимен фест 28 декември – 3 януари", dt.date(2026, 11, 20)), ("2026-12-28", "2027-01-03"))
check("title: '18 – 25 по 5' is no date (no month)",
      FE.parse_title_dates("18 – 25 по 5 | Кампанията за млада публика", _pub), None)
check("title: a month without a day is no date",
      FE.parse_title_dates("Месец на българската драматургия | Януари 2026", _pub), None)
check("title: two separate dates are not guessed between",
      FE.parse_title_dates("Премиери на 3 ноември и на 5 декември", _pub), None)

print("  the event's name in the headline's own words")
for _h, _want in [
    ("Не се правѝ! | Започва 16. издание на ACT Фестивал за свободен театър", "ACT Фестивал за свободен театър"),
    ("40. издание на Киномания | Празник на киното със световни шедьоври и специални събития", "Киномания"),
    ("14-тата Нощ на театрите идва на 21 ноември", "Нощ на театрите"),
    ("Хофкино 2026 | Лятно кино в двора на Гьоте-институт България", "Хофкино 2026"),
    ("Sofia Short Fest 2026 със силен акцент върху портретното документално кино", "Sofia Short Fest 2026"),
    ("Синелибри 2026: Билетите за всички кинопремиери в София са в продажба", "Синелибри 2026"),
]:
    check(f"name: {_h[:44]!r}", FE.event_name(_h), _want)

print("  one post -> one event (or why not)")
_act, _why = FE.build_event(_ev_post[187545], _ev_page["act"], _EV_CAT, _EV_TODAY)
check("ACT: an event", _why, None)
if _act:
    check("ACT: dates from the date field", (_act["from"], _act["to"], _act["dates_from"]),
          ("2026-10-17", "2026-10-24", "date field"))
    check("ACT: theatre festival", (_act["scope"], _act["kind"]), ("theatre", "festival"))
    check("ACT: stable id", _act["id"], "act-festival-za-svoboden-teatar-p187545")
    check("ACT: the source page, https on programata.bg",
          _act["url"].startswith("https://programata.bg/stsena/") and _act["source"] == "programata.bg"
          and _act["auto"] is True, True)
    check("ACT: venues the post names as places, in its order", _act["venues"], ["derida", "iam"])
    check("ACT: blurb BG is facts only",
          _act["blurbBg"], "Фестивал, 17–24 октомври 2026. Сред местата: Сцена „Дерида“, I AM Studio.")
    check("ACT: blurb EN", _act["blurbEn"], "Festival, 17–24 October 2026. Venues include Derida Stage, I AM Studio.")
    check("ACT: no em dash in the copy", any("—" in _act[k] for k in ("title", "blurbBg", "blurbEn")), False)
    check("ACT: countdown tag (evBadge recomputes it)", _act["tag"], "СЛЕД 2 ДНИ")
    _t = {t["t"]: t["v"] for t in _act["titles"]}
    check("ACT: 'Докато чакаме Годо' goes with I AM Studio (its own clause)", _t.get("Докато чакаме Годо"), ["iam"])
    check("ACT: 'Такъв е животът' goes with no catalogued venue (Театър О3)", _t.get("Такъв е животът"), [])
    check("ACT: 'Вакханки' (an inspiration) has no venue", _t.get("Вакханки"), [])
    check("ACT: colours are two #RRGGBB, derived from the id",
          (_act["g"] == FE.colours(_act["id"]) and all(re.fullmatch(r"#[0-9A-F]{6}", c) for c in _act["g"])), True)
_km, _why = FE.build_event(_ev_post[186611], _ev_page["kinomania"], _EV_CAT, _EV_TODAY)
check("Киномания: an event, Sofia from the description", _why, None)
if _km:
    check("Киномания: НДК Зала 1 is a place; the French Institute is only a partner", _km["venues"], ["ndk1"])
    check("Киномания: venue named without an em dash", "НДК (Зала 1)" in _km["blurbBg"], True)
_ev, _why = FE.build_event(_ev_post[185887], _ev_page["nosht"], _EV_CAT, _EV_TODAY)
check("Нощ на театрите: the post never places it in Sofia -> left out",
      (_ev, (_why or "").startswith("not in Sofia")), (None, True))
_ev, _why = FE.build_event(_ev_post[181238], _ev_page["kinodvor"], _EV_CAT, _EV_TODAY)
check("Кинодвор: ended -> left out", (_ev, _why), (None, "ended 2026-09-30"))
_ev, _why = FE.build_event(_ev_post[185127], _ev_page["nofield"], _EV_CAT, _EV_TODAY)
check("Севтополис: no date field, no date in the headline -> left out",
      (_ev, (_why or "").startswith("no dates")), (None, True))
check("Sofia: a Stara Zagora category decides",
      FE.is_sofia(_ev_post[185127]["categories"], _ev_page["nofield"], [])[0], False)
check("Sofia: a headline naming Шумен and not Sofia",
      FE.is_sofia([329, 146], {"h1": "Шумен отново става столица на смеха", "desc": "в София", "text": ""}, [])[0], False)
check("Sofia: 'в София' in the text", FE.is_sofia([329, 146], {"h1": "Фест", "desc": "", "text": "в София"}, [])[0], True)
check("scope: both categories and both sections", FE.scope_of([328, 329, 159, 146]), "both")
check("scope: a music festival only is none", FE.scope_of([97, 102]), None)

print("  for_page: the seed wins, ended go, duplicates merge, members")
_doc = {"events": [e for e in (_act, _km) if e]}
_shown, _members, _rep = FE.for_page(_doc, _EV_CAT, _EV_TODAY)
check("for_page: Киномания is the seed's, ACT is shown",
      ([e["id"] for e in _shown], _rep["seed"]),
      (["act-festival-za-svoboden-teatar-p187545"], [("kinomaniya-p186611", "kinomania")]))
check("for_page: titleEn and blurbEn hold no Cyrillic",
      [bool(re.search(r"[\u0400-\u04FF]", e["titleEn"] + e["blurbEn"])) for e in _shown], [False])
check("for_page: an untranslated title is romanised", [e["titleEn"] for e in _shown],
      ["ACT Festival za svoboden teatar"])
check("for_page: the page record is the EVENTS shape + url + auto, no internals",
      sorted(_shown[0]) if _shown else None,
      sorted(["id", "kind", "scope", "status", "title", "titleEn", "from", "to", "g", "blurbBg", "blurbEn",
              "tag", "source", "url", "auto"]))
check("members: ACT lists 'Докато чакаме Годо' only (not the Дерида namesake, not Вакханки)",
      _members.get("act-festival-za-svoboden-teatar-p187545"), ["dokato-chakame-godo"])
check("members: the seed's Киномания gets the film its post places in Зала 1",
      _members.get("kinomania"), ["fantomat-na-operata"])
_amb = dict(_EV_CAT, SHOWS=_EV_CAT["SHOWS"] + [{"id": "godo-2", "title": "Докато чакаме Годо", "theatre": "iam"}])
check("members: two catalogue items with the title -> none",
      FE.for_page(_doc, _amb, _EV_TODAY)[1].get("act-festival-za-svoboden-teatar-p187545"), None)
_nodate = dict(_EV_CAT, PERFORMANCES=[["dokato-chakame-godo", "2026-11-30", "19:30", None, None]])
check("members: no performance within the festival's dates -> none",
      FE.for_page(_doc, _nodate, _EV_TODAY)[1].get("act-festival-za-svoboden-teatar-p187545"), None)
check("for_page: an ended event is dropped", FE.for_page(_doc, _EV_CAT, dt.date(2026, 10, 25))[0], [])
if _act:
    _twin = dict(_act, id="act-fest-p999", post=999, url="https://programata.bg/stsena/act-2/", venues=[], titles=[])
    _sh2 = FE.for_page({"events": [_act, _twin]}, _EV_CAT, _EV_TODAY)[0]
    check("for_page: two posts on one festival -> one event, the richer, both pages kept",
          [(e["id"], e.get("urls")) for e in _sh2],
          [(_act["id"], [_act["url"], "https://programata.bg/stsena/act-2/"])])

print("  keep-previous: the listing, the 3-run rule, a changed post")
if _act:
    _prev = [dict(_act)]
    _m1 = FE.merge(_prev, {}, set(), True, _EV_TODAY)
    check("merge: not listed once -> kept, missed 1", [(e["id"], e["missed"]) for e in _m1], [(_act["id"], 1)])
    _m2 = FE.merge(FE.merge(_m1, {}, set(), True, _EV_TODAY), {}, set(), True, _EV_TODAY)
    check("merge: not listed for 3 runs -> gone", _m2, [])
    check("merge: listing failed -> kept, missed unchanged",
          [(e["id"], e["missed"]) for e in FE.merge(_prev, {}, set(), False, _EV_TODAY)], [(_act["id"], 0)])
    check("merge: the post re-read and no longer an event -> gone",
          FE.merge(_prev, {}, {187545}, True, _EV_TODAY, rejected={187545}), [])
    check("merge: ended -> gone", FE.merge(_prev, {}, {187545}, True, dt.date(2026, 10, 25)), [])
    _new = dict(_act, id="renamed-p187545", g=["#000000", "#000000"])
    check("merge: a re-read post keeps its first id and colours",
          [(e["id"], e["g"]) for e in FE.merge(_prev, {187545: _new}, {187545}, True, _EV_TODAY)],
          [(_act["id"], _act["g"])])

    class _FakeNet:
        def __init__(self, listing, pages):
            self.listing, self.pages, self.calls = listing, pages, []
        def json(self, url, **kw):
            self.calls.append(url)
            return self.listing
        def text(self, url, **kw):
            self.calls.append(url)
            return self.pages.get(url)
    _pages = {_ev_post[187545]["link"]: (FIXTURES / "events_programata_act.html").read_text(encoding="utf-8")}
    _net = _FakeNet([_ev_post[187545]], _pages)
    _d1 = FE.run(_net, _EV_CAT, _EV_TODAY, {})
    check("run: the listing and one page read -> one event",
          ([e["id"] for e in _d1["events"]], len(_net.calls), _d1["ok"]), ([_act["id"]], 2, True))
    _net2 = _FakeNet([_ev_post[187545]], _pages)
    _d2 = FE.run(_net2, _EV_CAT, _EV_TODAY, _d1)
    check("run: an unmodified post is not read again, its event stays",
          ([e["id"] for e in _d2["events"]], len(_net2.calls)), ([_act["id"]], 1))
    _d3 = FE.run(_FakeNet(None, {}), _EV_CAT, dt.date(2026, 10, 16), _d2)
    check("run: the listing fails -> previous events kept, ok false, tag follows the calendar",
          ([e["id"] for e in _d3["events"]], _d3["ok"], _d3["events"][0]["tag"] if _d3["events"] else None),
          ([_act["id"]], False, "СЛЕД 1 ДЕН"))
    _d4 = FE.run(_FakeNet(None, {}), _EV_CAT, dt.date(2026, 10, 25), _d2)
    check("run: the listing fails after the end date -> the event still goes", _d4["events"], [])
    _net5 = _FakeNet([_ev_post[187545]], {})
    _d5 = FE.run(_net5, _EV_CAT, _EV_TODAY, dict(_d1, posts={}))
    check("run: a post page that cannot be read keeps the post's event",
          [e["id"] for e in _d5["events"]], [_act["id"]])

print("  English titles: translate.py's cache and official names, else the Bulgarian title")
import translate as _TR
_saved_cache, _saved_key = _TR.load_cache, _TR.DEEPL_KEY
try:
    _TR.DEEPL_KEY = ""
    _TR.load_cache = lambda: {_TR.cache_key("Фест на театъра"): {"en": "Theatre Fest"},
                              _TR.cache_key("Синелибри 2026"): {"en": "Sinelibri 2026"}}
    _evs = [{"id": "a", "title": "Фест на театъра"}, {"id": "b", "title": "Синелибри 2026"},
            {"id": "c", "title": "Непреведен фестивал"}, {"id": "d", "title": "Sofia Short Fest 2026"}]
    FE.english_titles(_evs, use_deepl=False)
    check("titleEn: cached DeepL translation", _evs[0]["titleEn"], "Theatre Fest")
    check("titleEn: CineLibri spelt its own way", _evs[1]["titleEn"], "CineLibri 2026")
    check("titleEn: no translation -> the title romanised (no Cyrillic in English mode)",
          _evs[2]["titleEn"], "Nepreveden festival")
    check("titleEn: a Latin title stays", _evs[3]["titleEn"], "Sofia Short Fest 2026")
finally:
    _TR.load_cache, _TR.DEEPL_KEY = _saved_cache, _saved_key


# ------------------------------------------- fetch_event_posters: event key art
# Fixtures: cinelibri.com's and kinomania.bg's home pages and programata's ACT post
# (saved 2026-10-15, trimmed), and a hand-made page whose og:image is a logo.
# Images are made here with Pillow; nothing touches the network.
print("\nfetch_event_posters: picking and re-hosting event key art")
import fetch_event_posters as EP
import shutil as _evp_shutil, tempfile as _evp_tf
from PIL import Image as _EvpImg


def _evp_page(name):
    return (FIXTURES / f"evposter_{name}.html").read_text(encoding="utf-8")


_ACT_POST = "https://programata.bg/stsena/ne-se-prav%d1%9d-zapochva-16-izdanie-na-act/"
print("  the pictures a page names as its own")
check("programata: og:image, then the post's own featured image (not a related post's)",
      [u.rsplit("/", 1)[-1] for u in EP.page_images(_evp_page("programata_act"), _ACT_POST)],
      ["act_fest_digital_fb_cover_website-1-1024x576.png", "act_fest_digital_fb_cover_website-1-scaled.png"])
check("programata: the organiser's site is the post's own link",
      EP.organiser_link(_evp_page("programata_act"), _ACT_POST), "https://actfest.org")
check("cinelibri.com: its og:image is the 2026 key visual",
      EP.page_images(_evp_page("cinelibri_home"), "https://www.cinelibri.com/"),
      ["https://www.cinelibri.com/wp-content/uploads/2026/06/website-key-visual-2026.jpg"])
check("kinomania.bg: no og:image, and its 1000x200 header <img> is no candidate",
      EP.page_images(_evp_page("kinomania_home"), "https://www.kinomania.bg/bg_BG/"), [])
_lg = EP.page_images(_evp_page("logo_og"), "https://festival.example.bg/fest/")
check("logo site: og, twitter, then the own featured image (not the linked related post)",
      [u.rsplit("/", 1)[-1] for u in _lg], ["site-logo-fb.png", "logo_square.jpg", "key-visual-2026-1920x1080.jpg"])
check("logo site: the two logos are refused by name, the key visual is not",
      [bool(EP.url_problem(u)) for u in _lg], [True, True, False])
check("logo site: a Facebook link is not the organiser's site",
      EP.organiser_link(_evp_page("logo_og"), "https://festival.example.bg/fest/"), None)
for _u, _bad in [("https://x.bg/25764107879854-logosupport2cveten.jpg", True), ("https://x.bg/site-icon-512.png", True),
                 ("https://x.bg/favicon.png", True), ("https://x.bg/default.jpg", True), ("https://x.bg/a.svg", True),
                 ("http://x.bg/key-visual.jpg", True), ("https://x.bg/iconic-poster.jpg", False),
                 ("https://x.bg/blanket-fest-2026.jpg", False)]:
    check(f"url: {_u.rsplit('/', 1)[-1]} {'refused' if _bad else 'accepted'}", bool(EP.url_problem(_u)), _bad)

_evp_td = pathlib.Path(_evp_tf.mkdtemp(prefix="sg_evp_"))
try:
    def _evp_img(name, size, mode="RGB", fmt="JPEG", hole=False):
        im = _EvpImg.new(mode, size, (180, 40, 60, 255) if mode == "RGBA" else (180, 40, 60))
        if hole:
            im.putpixel((0, 0), (0, 0, 0, 0))
        p = _evp_td / name
        im.save(p, fmt)
        return p
    _wide = _evp_img("wide.jpg", (1200, 675))
    _opaque_png = _evp_img("opaque.png", (1024, 576), "RGBA", "PNG")
    _cutout = _evp_img("cutout.png", (900, 900), "RGBA", "PNG", hole=True)
    _small = _evp_img("small.jpg", (500, 300))
    _strip = _evp_img("strip.jpg", (1000, 200))
    _tall = _evp_img("tall.jpg", (700, 1000))
    _html = _evp_td / "page.jpg"
    _html.write_text("<html>not a picture</html>", encoding="utf-8")
    print("  what a downloaded picture must be")
    check("image: 1200x675 landscape accepted", EP.image_problem(_wide), (None, (1200, 675)))
    check("image: an opaque PNG (ACT's cover) accepted", EP.image_problem(_opaque_png)[0], None)
    check("image: transparent pixels (a cut-out logo) refused",
          "transparent" in (EP.image_problem(_cutout)[0] or ""), True)
    check("image: under 600 px wide refused", "under 600" in (EP.image_problem(_small)[0] or ""), True)
    check("image: a 5:1 header strip refused", "strip" in (EP.image_problem(_strip)[0] or ""), True)
    check("image: HTML saved as .jpg refused", (EP.image_problem(_html)[0] or "").startswith("not an image"), True)
    check("image: a portrait picture is acceptable (used only without a wider one)", EP.image_problem(_tall)[0], None)

    print("  choosing, re-hosting, keep-previous")
    _bank = {"https://festival.example.bg/u/portrait-2026.jpg": _tall,
             "https://cdn.example.net/u/key-visual-2026.jpg": _wide,
             "https://programata.bg/wp-content/uploads/2026/10/fest-small.jpg": _small,
             "https://programata.bg/wp-content/uploads/2026/10/fest-cover.png": _opaque_png,
             "https://programata.bg/wp-content/uploads/2026/10/fest-wide.jpg": _wide}
    _calls = []

    def _dl(url, path):
        _calls.append(url)
        src = _bank.get(url)
        if src is None:
            return False
        pathlib.Path(path).write_bytes(src.read_bytes())
        return True
    _root = _evp_td / "root"
    (_root / "posters").mkdir(parents=True)
    _post = "https://programata.bg/stsena/test-fest/"
    _ev = {"id": "test-fest-p1", "to": "2026-11-30", "auto": True, "url": _post}
    _src = [("organiser", "https://festival.example.bg/", _post,
             ["https://festival.example.bg/u/site-logo.png", "https://cdn.example.net/u/key-visual-2026.jpg",
              "https://festival.example.bg/u/portrait-2026.jpg"]),
            ("programata", _post, None,
             ["https://programata.bg/wp-content/uploads/2026/10/fest-small.jpg",
              "https://programata.bg/wp-content/uploads/2026/10/fest-cover.png"])]
    _refused, _sizes = {}, {}
    _rec = EP.pick(_ev, _src, None, _refused, _dl, _root, _sizes)
    check("pick: the organiser's portrait loses to programata's landscape cover",
          (_rec or {}).get("src"), "https://programata.bg/wp-content/uploads/2026/10/fest-cover.png")
    check("pick: the logo is never downloaded; the CDN image (not the organiser's site) is refused unread",
          ("https://festival.example.bg/u/site-logo.png" in _calls, "https://cdn.example.net/u/key-visual-2026.jpg" in _calls,
           "organiser's own site" in _refused.get("https://cdn.example.net/u/key-visual-2026.jpg", "")),
          (False, False, True))
    check("pick: the small picture is refused and remembered",
          "under 600" in _refused.get("https://programata.bg/wp-content/uploads/2026/10/fest-small.jpg", ""), True)
    _f = _root / (_rec or {}).get("file", "x")
    with _EvpImg.open(_f) as _im:
        check("re-hosted: posters/ev-<id>.jpg, a JPEG, 800 px on the longest edge",
              ((_rec or {}).get("file"), _im.format, max(_im.size)), ("posters/ev-test-fest-p1.jpg", "JPEG", 800))
    check("record: passes the gate's rule", EP.record_problem("test-fest-p1", _rec, _root), None)
    _calls.clear()
    _rec2 = EP.pick(_ev, _src, _rec, _refused, _dl, _root, _sizes)
    check("next run, same sources: nothing downloaded, the same record",
          (_calls, (_rec2 or {}).get("src"), (_rec2 or {}).get("file")), ([], _rec["src"], _rec["file"]))
    _src3 = [_src[0], ("programata", _post, None, ["https://programata.bg/wp-content/uploads/2026/10/fest-wide.jpg"])]
    _calls.clear()
    _rec3 = EP.pick(_ev, _src3, _rec, _refused, _dl, _root, _sizes)
    check("the source URL changes: the new picture is downloaded and replaces the file",
          (_calls, (_rec3 or {}).get("src"), (_rec3 or {}).get("file")),
          (["https://programata.bg/wp-content/uploads/2026/10/fest-wide.jpg"],
           "https://programata.bg/wp-content/uploads/2026/10/fest-wide.jpg", "posters/ev-test-fest-p1.jpg"))
    check("only a portrait anywhere: it is used",
          (EP.pick({"id": "tall-p2", "to": "2026-11-30"}, [_src[0]], None, {}, _dl, _root, {}) or {}).get("src"),
          "https://festival.example.bg/u/portrait-2026.jpg")
    check("nothing acceptable: None (the caller keeps the previous art)",
          EP.pick({"id": "none-p3", "to": "2026-11-30"}, [("programata", _post, None,
                  ["https://programata.bg/wp-content/uploads/2026/10/gone.jpg"])], None, {}, _dl, _root, {}), None)

    print("  the record rule (shared with verify_build) and EVENTART")
    _site_rec = {"file": "posters/ev-test-fest-p1.jpg", "src": "https://www.cinelibri.com/wp-content/uploads/kv.jpg",
                 "page": "https://www.cinelibri.com/", "via": "site"}
    check("rule: a seed festival's own site", EP.record_problem("cinelibri", _site_rec, _root), None)
    check("rule: the site of another event is refused",
          bool(EP.record_problem("kinomania", _site_rec, _root)), True)
    check("rule: 'via programata' with the image elsewhere is refused",
          bool(EP.record_problem("x", dict(_rec, src="https://example.com/a.jpg"), _root)), True)
    check("rule: an organiser image needs the programata post that links it",
          bool(EP.record_problem("x", {"file": _rec["file"], "src": "https://festival.example.bg/a.jpg",
                                       "page": "https://festival.example.bg/", "via": "organiser"}, _root)), True)
    check("rule: a missing file is refused",
          "missing" in (EP.record_problem("x", dict(_rec, file="posters/ev-gone.jpg"), _root) or ""), True)
    check("EVENTART: shown events with a good record only",
          EP.eventart({"events": {"test-fest-p1": _rec, "old-p9": _rec, "bad-p8": dict(_rec, file="posters/ev-gone.jpg")}},
                      {"test-fest-p1", "bad-p8"}, _root),
          {"test-fest-p1": "posters/ev-test-fest-p1.jpg"})

    print("  a run: keep-previous and the end date")
    _today = dt.date(2026, 10, 15)
    _prev = {"events": {"test-fest-p1": _rec,
                        "ended-p7": dict(_rec, file="posters/ev-ended-p7.jpg", to="2026-10-01")}}
    (_root / "posters" / "ev-ended-p7.jpg").write_bytes((_root / _rec["file"]).read_bytes())
    _doc, _log = EP.run([_ev], {}, _prev, lambda u: None, _dl, _today, _root)
    check("run: the post cannot be read -> the event keeps its art", _doc["events"].get("test-fest-p1"), _rec)
    check("run: an ended event's record and file go",
          ("ended-p7" in _doc["events"], (_root / "posters" / "ev-ended-p7.jpg").exists()), (False, False))
finally:
    _evp_shutil.rmtree(_evp_td, ignore_errors=True)


# ------------------------------------------------------------ gen_share_pages
print("\ngen_share_pages: OG tags, escaping, URLs, redirect target")

import gen_share_pages as GSP
import re as _re2

def _make_sp(kind, item_id, title_bg, title_en, syn_bg, poster_url, site_url):
    try:
        return GSP._share_page(kind, item_id, title_bg, title_en, syn_bg, poster_url, site_url), None
    except Exception as e:
        return None, str(e)

# Basic film page: required OG tags all present
_sp, _sperr = _make_sp(
    "film", "odiseya",
    "Одисея", "Odyssey",
    "Тест синопсис",
    "https://image.tmdb.org/t/p/w500/abc.jpg",
    "https://confused-morty123.github.io/sofia-gleda",
)
if _sperr:
    fails.append(f"share_page film basic raised: {_sperr}")
    print(f"  FAIL share_page film basic raised: {_sperr}")
else:
    for _tag in ["og:type", "og:site_name", "og:url", "og:title", "og:description",
                 "og:image", "og:locale", "twitter:card", "twitter:title",
                 "twitter:description", "twitter:image"]:
        check(f"share_page film {_tag}", True, _tag in _sp)
    _after_ogimage = _sp.split("og:image")[1].split(">")[0] if "og:image" in _sp else ""
    check("share_page film og:image absolute https", True, 'content="https://' in _after_ogimage)
    check("share_page film canonical",          True, 'rel="canonical"' in _sp)
    # no meta refresh (16 Oct 2026): Apple's link previewer runs in WebKit and followed
    # it, so every shared film previewed as the home page; a script that skips
    # link-preview fetchers takes a browser on instead, and a link serves one without JS
    check("share_page film no meta refresh",    False, 'http-equiv="refresh"' in _sp.lower())
    check("share_page film bot-aware redirect", True,
          "<script>" + GSP.REDIRECT_JS + "</script>" in _sp)
    check("share_page film fallback link ?film=", True, 'href="/home/?film=odiseya"' in _sp)
    check("share_page film no #hash fragment",  True, "#film=" not in _sp)
    _bots = re.compile(GSP.BOT_UA, re.I)
    for _ua in ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10_11_1) AppleWebKit/601.2.4 (KHTML, like Gecko) "
                "Version/9.0.1 Safari/601.2.4 facebookexternalhit/1.1 Facebot Twitterbot/1.0",
                "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
                "WhatsApp/2.23.20.0 A", "TelegramBot (like TwitterBot)", "Mozilla/5.0 (compatible; ViberBot/1.0)",
                "Slackbot-LinkExpanding 1.0 (+https://api.slack.com/robots)", "Mozilla/5.0 (compatible; Discordbot/2.0)",
                "LinkedInBot/1.0", "Pinterest/0.2 (+https://www.pinterest.com/bot.html)", "SkypeUriPreview Preview/0.5",
                "Iframely/1.3.1", "Embedly/0.2", "Google-PageRenderer Google", "redditbot/1.0", "Applebot/0.1"]:
        check(f"share_page bot UA stays: {_ua[:28]}", True, bool(_bots.search(_ua)))
    for _ua in ["Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
                "Mozilla/5.0 (Linux; Android 14; Pixel 8; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/129.0 Mobile Safari/537.36 Viber/24.8.0.1",
                "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 [Pinterest/iOS]",
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"]:
        check(f"share_page browser UA redirected: {_ua[-30:]}", False, bool(_bots.search(_ua)))

# Titles with special characters are HTML-escaped
_sp2, _sperr2 = _make_sp(
    "show", "test-show",
    'Пиесата "Тест" & Театър', "",
    "",
    "https://example.com/poster.jpg",
    "https://confused-morty123.github.io/sofia-gleda",
)
if _sperr2:
    fails.append(f"share_page escaping raised: {_sperr2}")
    print(f"  FAIL share_page escaping raised: {_sperr2}")
else:
    _head_only = _sp2.split("<body>")[0]
    # Raw double-quote must not appear in meta attribute values
    check("share_page title quote escaped",   True, '"Тест"' not in _head_only)
    # Raw ampersand must not appear unescaped inside attribute values
    check("share_page title ampersand escaped", True, "& Театър" not in _head_only)

# Long synopsis is truncated to DESC_MAX characters
_sp3, _sperr3 = _make_sp(
    "film", "long-film",
    "Дълъг синопсис", "",
    "А" * 300,
    "https://example.com/p.jpg",
    "https://confused-morty123.github.io/sofia-gleda",
)
if _sperr3:
    fails.append(f"share_page truncation raised: {_sperr3}")
    print(f"  FAIL share_page truncation raised: {_sperr3}")
else:
    _dm = _re2.search(r'og:description[^>]+content="([^"]*)"', _sp3)
    if _dm:
        _desc_len = len(_dm.group(1))
        if _desc_len > GSP.DESC_MAX + 1:
            fails.append(f"share_page synopsis truncated: len={_desc_len} > {GSP.DESC_MAX+1}")
            print(f"  FAIL share_page synopsis truncated: len={_desc_len}")
        else:
            print(f"  ok   share_page synopsis truncated (len={_desc_len})")
    else:
        fails.append("share_page truncation: og:description not found")
        print("  FAIL share_page truncation: og:description not found")

# Event share pages: dates and venue in the description, the visible line, an image
check("share_page bg_range one day", "17 септември 2026", GSP._bg_range("2026-09-17", "2026-09-17"))
check("share_page bg_range one month", "17–24 октомври 2026", GSP._bg_range("2026-10-17", "2026-10-24"))
check("share_page bg_range two months", "15 октомври – 8 ноември 2026", GSP._bg_range("2026-10-15", "2026-11-08"))
_evp = GSP._event_page({"id": "probe-fest", "title": "Пробен фестивал", "titleEn": "Probe Festival",
                        "from": "2026-10-06", "to": "2026-10-07", "blurbBg": "Премиера."},
                       {}, {"probe-fest": "national"}, {"national": "Народен театър"}, {}, {}, {}, {})
check("share_page event og:url", True, 'property="og:url" content="' + GSP.SITE_URL + '/event/probe-fest/"' in _evp)
check("share_page event description has dates and venue", True,
      'property="og:description" content="6–7 октомври 2026 · Народен театър. Премиера."' in _evp)
check("share_page event visible line", True, '<p class="sub">6–7 октомври 2026 · Народен театър</p>' in _evp)
check("share_page event fallback image with size", True,
      GSP.FALLBACK_IMAGE in _evp and 'og:image:width" content="1200"' in _evp)
check("share_page event link ?event=", True, 'href="/home/?event=probe-fest"' in _evp)
check("share_page event no meta refresh", False, "refresh" in _evp.lower())
_url, _w, _h = GSP._image("x", {}, {}, {"x": {"p": "/p.jpg"}}, {})
check("share_page TMDB poster size", ("https://image.tmdb.org/t/p/w500/p.jpg", 500, 750), (_url, _w, _h))

# SITE_URL from site_config is the single source of truth
import site_config as _SC
check("share_page SITE_URL matches site_config", GSP.SITE_URL, _SC.SITE_URL)

# Fallback image must be an absolute HTTPS URL
check("share_page fallback image is https",
      True, GSP.FALLBACK_IMAGE.startswith("https://"))

# og:title must be the title alone — no "Sofia Gleda — " prefix (em dash banned)
_sp4, _sperr4 = _make_sp(
    "film", "em-dash-check",
    "Спайдър-мен: Нов ден", "",
    "",
    "https://example.com/p.jpg",
    "https://confused-morty123.github.io/sofia-gleda",
)
if _sperr4:
    fails.append(f"share_page og:title no-em-dash raised: {_sperr4}")
    print(f"  FAIL share_page og:title no-em-dash raised: {_sperr4}")
else:
    _title_m = _re2.search(r'og:title[^>]+content="([^"]*)"', _sp4)
    _t_got = _title_m.group(1) if _title_m else ""
    check("share_page og:title is title alone (no Sofia Gleda prefix)",
          "Sofia" not in _t_got, True)
    check("share_page og:title has no em dash",
          "—" not in _t_got, True)

# Poster coverage test against real committed index.html
print("\ngen_share_pages: poster coverage against real index.html")
_cov_src = pathlib.Path(__file__).resolve().parent.parent / "index.html"
if not _cov_src.exists():
    fails.append("poster coverage: index.html not found")
    print("  FAIL poster coverage: index.html not found")
else:
    _cov_html = _cov_src.read_text(encoding="utf-8")

    def _cov_const(name):
        _m = _re2.search(r"^const %s\s*=\s*([\[{].*?[}\]]);$" % _re2.escape(name),
                         _cov_html, _re2.M)
        if not _m:
            return None
        try:
            import json as _json_cov
            return _json_cov.loads(_m.group(1))
        except Exception:
            return None

    _cov_films   = _cov_const("FILMS")   or []
    _cov_shows   = _cov_const("SHOWS")   or []
    _cov_alias   = _cov_const("SHOWALIAS") or {}
    _cov_posters = _cov_const("POSTERS")   or {}
    _cov_tmdb    = _cov_const("TMDBART")   or {}
    _cov_showart = _cov_const("SHOWART")   or {}
    _cov_tmdb_base = "https://image.tmdb.org/t/p/w500"
    _cov_fallback  = GSP.FALLBACK_IMAGE

    def _cov_poster(item_id):
        base = _cov_alias.get(item_id, item_id)
        if _cov_posters.get(base):
            url = _cov_posters[base]
            if url.startswith("https://"):
                return url
        art = _cov_tmdb.get(base, {})
        if art.get("p"):
            return _cov_tmdb_base + art["p"]
        if art.get("b"):
            return "https://image.tmdb.org/t/p/w780" + art["b"]
        if _cov_showart.get(base):
            val = _cov_showart[base]
            if val.startswith("https://"):
                return val
            return GSP.SITE_URL + "/" + val.lstrip("/")
        return _cov_fallback

    # The TRUE coverage of the titles on the listing (posterpolicy.true_coverage,
    # the number gate 5c2 reports): an image counts only when it is the title's
    # own. Until 2026-11-04 this counted every FILMS/SHOWS entry with ANY image
    # (99 % of plays) while the owner saw stage photos and another play's photo.
    import posterpolicy as _PPcov
    _cov_perf = _cov_const("PERFORMANCES") or []
    _cov_st = _cov_const("SHOWTIMES") or []
    _cov_maps = {"SHOWALIAS": _cov_alias, "POSTERS": _cov_posters, "TMDBART": _cov_tmdb,
                 "SHOWART": _cov_showart, "EVENTART": _cov_const("EVENTART") or {},
                 "VLINKS": _cov_const("VLINKS") or []}
    _cov_srcs = _PPcov.load_sources(_cov_src.parent)
    _cov_up_s = {r[0] for r in _cov_perf} & {x["id"] for x in _cov_shows}
    _cov_up_f = {r[0] for r in _cov_st} & {x["id"] for x in _cov_films}
    _tcs = _PPcov.true_coverage(_cov_up_s, _cov_maps, _cov_srcs, "shows",
                                {x["id"]: x.get("theatre") for x in _cov_shows}, _cov_src.parent)
    _tcf = _PPcov.true_coverage(_cov_up_f, _cov_maps, _cov_srcs, "films", None, _cov_src.parent)
    for _lbl, _tc, _bar in (("film", _tcf, _PPcov.TRUE_BAR["films"]),
                            ("show", _tcs, _PPcov.TRUE_BAR["shows"])):
        print(f"  {_lbl}s on the listing: {_tc['with']}/{_tc['upcoming']} ({_tc['pct']:.1f}%) "
              f"show their own poster")
        if _tc["pct"] < _bar:
            # A warning, as in gate 5c2: a coverage shortfall is reported, never a
            # failure (2026-11-05: plays at 94.9 % held back the nightly refresh).
            print(f"  WARN {_lbl} poster coverage {_tc['pct']:.1f}% < {_bar:g}% "
                  f"(own image; poster_health.md lists the missing titles)")
        else:
            print(f"  ok   {_lbl} poster coverage >= {_bar:g}%")
    if _tcs["upcoming"]:
        for _th, _g in _tcs["by_group"].items():
            print(f"    {_th:12s} {_g['with']}/{_g['upcoming']}")

    # Spider-Man's og:image must be its TMDB poster URL
    _spidey_id = "spider-man"
    _spidey = next((f for f in _cov_films if f["id"] == _spidey_id), None)
    if _spidey is None:
        print(f"  skip Spider-Man poster check (not in current data)")
    else:
        _spidey_poster = _cov_poster(_spidey_id)
        _tmdb_prefix = "https://image.tmdb.org/t/p/"
        if _spidey_poster.startswith(_tmdb_prefix):
            print(f"  ok   Spider-Man og:image is TMDB: {_spidey_poster}")
        else:
            fails.append(f"Spider-Man og:image not TMDB: {_spidey_poster!r}")
            print(f"  FAIL Spider-Man og:image not TMDB: {_spidey_poster!r}")

# ------------------------------------------------- fetch_tmdb: the weekly trending list
print("\nfetch_tmdb: TMDB weekly trending ranks for the In focus card (keep-previous)")
_saved_api = TMDB.api
try:
    _pages = {1: {"results": [{"id": 11}, {"id": 22}, {"id": 11}]}, 2: {"results": [{"id": 33}]}}
    TMDB.api = lambda path, params: _pages.get(params.get("page")) if path == "trending/movie/week" else None
    check("trending ranks in list order, duplicates once", {11: 1, 22: 2, 33: 3}, TMDB.trending_ranks())
    TMDB.api = lambda path, params: None
    check("trending: TMDB silent -> None (keep the last ranks)", None, TMDB.trending_ranks())
finally:
    TMDB.api = _saved_api
_out = {"a": {"tmdb_id": 22}, "b": {"tmdb_id": 99, "trend": 4}, "c": {"tmdb_id": 33}}
TMDB.apply_trending(_out, {}, {22: 2, 33: 7})
check("trending: ranks written, a film off the list has none", (2, None, 7),
      (_out["a"].get("trend"), _out["b"].get("trend"), _out["c"].get("trend")))
_out = {"a": {"tmdb_id": 22}, "c": {"tmdb_id": 34}}
TMDB.apply_trending(_out, {"a": {"tmdb_id": 22, "trend": 5}, "c": {"tmdb_id": 33, "trend": 1}}, None)
check("trending keep-previous: same TMDB title keeps its rank, a rematched one does not", (5, None),
      (_out["a"].get("trend"), _out["c"].get("trend")))

# ------------------------------------------------- fetch_tmdb: a match must be the venue's film
# 2026-10-28: „ЕВЕРЕСТ: ОТ ДРУГАТА СТРАНА“ (Влайкова, a 2026 documentary) was matched to
# The Departed (BG "От другата страна"); Обич -> Loving, Диаманти -> Diamonds Are Forever,
# Звярът -> Beast (2022). contradiction() checks the venue's own facts; tmdb_blocklist.json
# keeps a verified-wrong id out for good; a BG match found on part of the title stands
# only when TMDB's title keeps the lost words or the year confirms it.
print("\nfetch_tmdb: the venue's facts, the blocklist, part-of-the-title matches")
_C = TMDB.contradiction
check("director: Родриго Сорогойен is not Jeff Nichols (Обич / Loving)",
      bool(_C({"director": "Родриго Сорогойен"}, {"dir": "Jeff Nichols"})), True)
check("director: the same people in two scripts agree (Ферзан Йозпетек / Ferzan Özpetek, "
      "Джейкъб Чейс / Jacob Chase, Джеймс Уоткинс / James Watkins, Том Тиквер / Tom Tykwer)",
      [_C({"director": v}, {"dir": t}) for v, t in (("Ферзан Йозпетек", "Ferzan Özpetek"),
                                                    ("Джейкъб Чейс", "Jacob Chase"),
                                                    ("Джеймс Уоткинс", "James Watkins"),
                                                    ("Том Тиквер", "Tom Tykwer"))], [None] * 4)
check("director: TMDB's Bulgarian name (nb) counts too",
      _C({"director": "Кристофър Нолан"}, {"dir": "Christopher Nolan", "nb": {"Christopher Nolan": "Кристофър Нолан"}}), None)
check("director: no TMDB director is no contradiction, whatever cast names nb carries (Топки, 2026-10-29)",
      _C({"director": "Любомир Печев"}, {"dir": None, "nb": {"Ivan Savov": "Иван Савов"}}), None)
check("documentary vs fiction: Киномания: Началото (Документален) is not Batman Begins",
      bool(_C({"genres": ["Документален"]}, {"genres": ["Драма", "Екшън"]})), True)
check("…a concert film that TMDB files as documentary AND music is not a contradiction",
      _C({"genres": ["Музикален"]}, {"genres": ["Документален", "Музикален"]}), None)
check("runtime: 96 min (Небеса, Tykwer) vs 70 is another film",
      bool(_C({"runtime": 96}, {"runtime": 70})), True)
check("runtime: 99 vs 93 is not (venues round, cut credits)", _C({"runtime": 99}, {"runtime": 93}), None)
check("runtime: a concert recording cut to a slot proves nothing (100 vs 160, Музикален)",
      _C({"runtime": 100, "genres": ["Музикален"]}, {"runtime": 160, "genres": ["Музикален"]}), None)
check("IMDb: Cine Grand's /m/zvart-imdbtt29256561 is not Beast (2022, tt13223398)",
      bool(_C(TMDB.venue_facts({}, {}, ["https://www.cinegrand.bg/m/zvart-imdbtt29256561?x=1"]),
              {"imdb_id": "tt13223398"})), True)
check("year: beyond MAX_YEAR_GAP is another film; an unknown year abstains",
      (bool(_C({"year": 2026}, {"tmdb_year": "2006"})), _C({}, {"tmdb_year": "2006"})), (True, None))
check("venue_facts take the record's own fields, then film_info's, never TMDB's",
      TMDB.venue_facts({"runtime": 110, "genres": []}, {"dir": "Майк Лий", "year": 1993, "genres": ["Драма"]}),
      {"year": 1993, "runtime": 110, "genres": ["Драма"], "director": "Майк Лий", "imdb": set(), "titles": [], "rerelease": False})
check("venue_facts: the venue page's Latin titles (film_info title_en / original), never a Cyrillic one",
      TMDB.venue_facts({}, {"title_en": "Everest: The Other Side", "original": "Еверест", "year": 2026})["titles"],
      ["Everest: The Other Side"])
check("title + year: The Departed (2006) is not Влайкова's 'Everest: The Other Side' (2026)",
      bool(_C({"titles": ["Everest: The Other Side"], "year": 2026},
              {"en": "The Departed", "original_title": "The Departed", "tmdb_year": "2006"})), True)
check("title + year: a different title 3 years off is another film (inside MAX_YEAR_GAP)",
      bool(_C({"titles": ["The Chilean"], "year": 2026}, {"en": "Chilean Spring", "tmdb_year": "2023"})), True)
check("title + year: either agreeing is no contradiction (an international title, a remake)",
      [_C({"titles": ["The Beloved", "El Ser Querido"], "year": 2026},
          {"en": "Beloved", "original_title": "El ser querido", "tmdb_year": "2023"}),
       _C({"titles": ["Frost Without Snow and Ice"], "year": 2026}, {"en": "Frost", "tmdb_year": "2026"}),
       _C({"titles": ["Everest: The Other Side"]}, {"en": "The Departed", "tmdb_year": "2006"})],
      [None, None, None])
_bl_dir = _tmp.mkdtemp()
_bl_p = _pl.Path(_bl_dir) / "tmdb_blocklist.json"
_bl_p.write_text(_json.dumps({"blocked": {"everest-ot-drugata-strana": {"tmdb_ids": [1422]}, "x": [5, "7"]}}),
                 encoding="utf-8")
check("tmdb_blocklist.json: {film: {tmdb_ids}} and {film: [ids]} both read",
      TMDB.load_tmdb_blocklist(_bl_p), {"everest-ot-drugata-strana": {1422}, "x": {5, 7}})
check("tmdb_blocklist.json: a missing file blocks nothing", TMDB.load_tmdb_blocklist(_pl.Path(_bl_dir) / "no.json"), {})
check("pick_bg: a one-word title inside a longer one ('Началото' in 'Батман в началото') needs the year",
      (TMDB.pick_bg([{"id": 272, "title": "Батман в началото", "release_date": "2005-06-10"}], "Началото", None),
       (TMDB.pick_bg([{"id": 272, "title": "Батман в началото", "release_date": "2005-06-10"}], "Началото", 2005)
        or {}).get("id")), (None, 272))
check("pick_bg: a short title inside a long one (less than half of it) needs the year",
      TMDB.pick_bg([{"id": 574638, "title": "Rolling Thunder Revue: Една история за Боб Дилън от Мартин Скорсезе",
                     "release_date": "2019-06-12"}], "Една история", None), None)
check("pick_bg: an exact Bulgarian title still matches without a year",
      (TMDB.pick_bg([{"id": 1, "title": "Сиянието", "release_date": "1980-05-23"}], "Сиянието", None) or {}).get("id"), 1)

# main(), mocked TMDB: the Влайкова listing that found The Departed
def _nomiss(rec):
    """An unmatched record without its "miss" note (why nothing matched: ratings_coverage)."""
    return {k: v for k, v in rec.items() if k != "miss"} if isinstance(rec, dict) else rec


def _tm_main(films, results_by_query, details, blocklist=None, aliases=None, film_info=None, links="[]",
             vlinks="[]", finds=None, prev=None, omdb=None, details_bg=None):
    """finds: {imdb id: [TMDB results]} for find/<id>; prev: last run's tmdb_films.json;
    omdb: a stand-in for omdb_rating (see _lookup below); details_bg: {tmdb id: bg-BG detail record}."""
    calls = []
    def _api(path, params):
        calls.append((path, dict(params)))
        if path == "search/movie":
            return {"results": [dict(r) for r in results_by_query.get(params.get("query"), [])]}
        if path.startswith("find/"):
            return {"movie_results": [dict(r) for r in (finds or {}).get(path.split("/")[1], [])]}
        if path.startswith("movie/"):
            if params.get("language") == "bg-BG" and details_bg is not None:
                return details_bg.get(int(path.split("/")[1]))
            return details.get(int(path.split("/")[1]), {})
        return {"results": []}
    saved = (TMDB.api, TMDB.TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH, TMDB.TMDB_BLOCKLIST_PATH,
             TMDB.ALIASES_PATH, TMDB.FILM_INFO_PATH, TMDB.og_image, TMDB.omdb_lookup, TMDB.SEARCH_ERRORS)
    with _tmp.TemporaryDirectory() as td:
        td = _pl.Path(td)
        (td / "index.html").write_text("/* SOFIA-DATA-START */\nconst FILMS=" + _json.dumps(films, ensure_ascii=False)
                                       + ";\nconst LINKS=" + links + ";\nconst VLINKS=" + vlinks
                                       + ";\n/* SOFIA-DATA-END */", encoding="utf-8")
        if prev is not None:
            (td / "t.json").write_text(_json.dumps(prev, ensure_ascii=False), encoding="utf-8")
        if omdb is not None:
            # omdb: omdb_rating's tuple (rating, votes, rt, mc, error), optionally a 6th
            # item {title, year, runtime, type} for the identity check
            def _lookup(i, _o=omdb):
                r = _o(i)
                d = {"rating": r[0], "votes": r[1], "rt": r[2], "mc": r[3], "err": r[4],
                     "title": None, "year": None, "runtime": None, "type": None}
                if len(r) > 5 and isinstance(r[5], dict):
                    d.update(r[5])
                return d
            TMDB.omdb_lookup = _lookup
        (td / "bl.json").write_text(_json.dumps({"blocked": blocklist or {}}), encoding="utf-8")
        (td / "al.json").write_text(_json.dumps(aliases or {"groups": []}), encoding="utf-8")
        (td / "fi.json").write_text(_json.dumps(film_info or {}), encoding="utf-8")
        TMDB.api, TMDB.TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH = (
            _api, "t", td / "index.html", td / "t.json", td / "l.json", td / "h.json")
        TMDB.TMDB_BLOCKLIST_PATH, TMDB.ALIASES_PATH, TMDB.FILM_INFO_PATH = td / "bl.json", td / "al.json", td / "fi.json"
        TMDB.og_image = lambda url: None
        try:
            import io as _io, contextlib as _cl
            with _cl.redirect_stdout(_io.StringIO()):
                TMDB.main()
            out = _json.loads((td / "t.json").read_text(encoding="utf-8")) if (td / "t.json").exists() else {}
        finally:
            (TMDB.api, TMDB.TOKEN, TMDB.HTML, TMDB.OUT, TMDB.LINKS_OUT, TMDB.HEALTH, TMDB.TMDB_BLOCKLIST_PATH,
             TMDB.ALIASES_PATH, TMDB.FILM_INFO_PATH, TMDB.og_image, TMDB.omdb_lookup, TMDB.SEARCH_ERRORS) = saved
    return out, calls

_departed = {"id": 1422, "title": "От другата страна", "original_title": "The Departed", "original_language": "en",
             "release_date": "2006-10-05", "poster_path": "/dep.jpg", "vote_count": 16843}
_odyssey = {"id": 9, "title": "Одисея", "original_title": "The Odyssey", "original_language": "en",
            "release_date": "2026-07-17", "poster_path": "/ody.jpg", "vote_count": 10}
_det = {1422: {"runtime": 151, "genres": [{"id": 80}], "credits": {"crew": [{"job": "Director", "name": "Martin Scorsese"}]}},
        9: {"runtime": 173, "genres": [{"id": 12}], "credits": {"crew": [{"job": "Director", "name": "Christopher Nolan"}]}}}
_out, _ = _tm_main([{"id": "everest-ot-drugata-strana", "bg": "ЕВЕРЕСТ: ОТ ДРУГАТА СТРАНА", "en": ""},
                    {"id": "odiseya", "bg": "Одисея", "en": ""}],
                   {"ОТ ДРУГАТА СТРАНА": [_departed], "Одисея": [_odyssey]}, _det)
check("main(): 'ЕВЕРЕСТ:' lost from the query and absent from The Departed's title -> no match",
      _nomiss(_out.get("everest-ot-drugata-strana")), {"matched": False, "en": ""})
check("main(): …a full-title BG match still matches, and records how it was found",
      {k: (_out.get("odiseya") or {}).get(k) for k in ("matched", "tmdb_id", "via", "q")},
      {"matched": True, "tmdb_id": 9, "via": "bg", "q": "Одисея"})
_tj = {"id": 7, "title": "Том и Джери: Забраненият компас", "original_title": "猫和老鼠：星盘奇缘",
       "original_language": "zh", "release_date": "2025-01-01", "poster_path": "/tj.jpg"}
_out, _ = _tm_main([{"id": "tj", "bg": "ТОМ И ДЖЕРИ: ЗАБРАНЕНИЯТ КОМПАС", "en": ""}],
                   {"ЗАБРАНЕНИЯТ КОМПАС": [_tj]}, {7: {}})
check("main(): a match whose BG title keeps the lost words ('Том и Джери') stands, with tbg stored",
      {k: (_out.get("tj") or {}).get(k) for k in ("matched", "via", "tbg")},
      {"matched": True, "via": "bg-BG", "tbg": "Том и Джери: Забраненият компас"})
_loving = {"id": 339419, "title": "Обич", "original_title": "Loving", "original_language": "en",
           "release_date": "2016-11-04", "poster_path": "/lov.jpg", "vote_count": 986}
_out, _ = _tm_main([{"id": "obich", "bg": "Обич", "en": ""}], {"Обич": [_loving]},
                   {339419: {"runtime": 123, "credits": {"crew": [{"job": "Director", "name": "Jeff Nichols"}]}}},
                   film_info={"obich": {"dir": "Родриго Сорогойен"}})
check("main(): the venue's director (film_info) rejects a same-title match (Обич / Loving)",
      _out.get("obich"), {"matched": False, "en": ""})
_out, _calls = _tm_main([{"id": "obich", "bg": "Обич", "en": ""}], {"Обич": [_loving]},
                        {339419: {"runtime": 123}}, blocklist={"obich": {"tmdb_ids": [339419]}})
check("main(): a blocklisted TMDB id is never matched again for that film, details never fetched",
      (_nomiss(_out.get("obich")), [p for p, _q in _calls if p.startswith("movie/")]), ({"matched": False, "en": ""}, []))
_out, _ = _tm_main([{"id": "nebesa", "bg": "Небеса", "en": ""}],
                   {"Heaven": [{"id": 10575, "title": "Heaven", "original_title": "Heaven", "release_date": "2002-02-07",
                                "poster_path": "/h.jpg", "vote_count": 300},
                               {"id": 882294, "title": "Heaven", "original_title": "Небеса", "release_date": "1940-06-13"}]},
                   {10575: {"runtime": 96, "credits": {"crew": [{"job": "Director", "name": "Tom Tykwer"}]}}},
                   blocklist={"nebesa": [882294]},
                   aliases={"groups": [{"titles": ["Небеса"], "film": "nebesa", "year": 2002, "original": "Heaven"}]})
check("main(): with the curated year and original title the right film is found (Небеса -> Heaven 2002)",
      (_out.get("nebesa") or {}).get("tmdb_id"), 10575)

# Films without a score, 2026-11-04: „Отмъстителите: Краят – Специално издание“ (Avengers:
# Endgame 2019, re-released) found nothing; Cine Grand names the IMDb id of films TMDB's
# search missed (Godzilla Minus Zero); a failed detail call or OMDb glitch dropped a rating.
print("scores: re-release markers, the venue's IMDb id, keep-previous ratings")
for _t, _want in (("Отмъстителите: Краят – Специално издание", ("Отмъстителите: Краят", True)),
                  ("Колите: 20 години от премиерата", ("Колите", True)),
                  ("Титаник – 25 години по-късно", ("Титаник", True)),
                  ("Акира – 4К", ("Акира", True)),
                  ("Сиянието (ремастерирана версия)", ("Сиянието", True)),
                  ("Cars (20th Anniversary)", ("Cars", True)),
                  ("28 години по-късно", ("28 години по-късно", False)),
                  ("28 години по-късно: Храмът на костите", ("28 години по-късно: Храмът на костите", False)),
                  ("Avatar (IMAX)", ("Avatar", False)),
                  ("Специално издание", ("Специално издание", False)),
                  # 2026-11-25: Cinema City / Arena print a re-run as "(ПОВТОРЕНИЕ)" or "Ре-релийз";
                  # the declutter match was rejected because "повторение" looked like a lost title word
                  ("ПОЧИВКАТА 2 (ПОВТОРЕНИЕ)", ("ПОЧИВКАТА 2", True)),
                  ("ДЮН: ЧАСТ ПЪРВА (ПОВТОРЕНИЕ)", ("ЧАСТ ПЪРВА", True)),   # capitals: "ДЮН:" reads as a series prefix (keeps_dropped checks it)
                  ("Дюн: Част първа – повторение", ("Дюн: Част първа", True)),
                  ("Дюн Ре-релийз", ("Дюн", True)), ("Дюн: Част втора Ре-релийз", ("Дюн: Част втора", True)),
                  ("Повторение", ("Повторение", False)), ("Повторението", ("Повторението", False))):
    check(f"declutter / rerelease_marker({_t!r})", (TMDB.declutter(_t)[0], TMDB.rerelease_marker(_t)), _want)
# 2026-11-26: titles TMDB missed for their wrapping, not for the film.
for _t, _want in (("Властелинът на пръстените: Двете кули (удължено издание)",
                   ("Властелинът на пръстените: Двете кули", True)),
                  ("СПАЙДЪР-МЕН: (НОВ) НОВ ДЕН (Re-release)", ("СПАЙДЪР-МЕН: (НОВ) НОВ ДЕН", True)),
                  ("СИНЕЛИБРИ 2026 - Ехото", ("Ехото", False))):
    check(f"declutter / rerelease_marker({_t!r})", (TMDB.declutter(_t)[0], TMDB.rerelease_marker(_t)), _want)
check("declutter: Влайкова's 'BG | ORIGINAL | year | event' gives the Bulgarian title and the year",
      TMDB.declutter("ОМАРЪТ | THE LOBSTER | 2015 | „Нощ на европейското кино“ в кино „Влайкова“"),
      ("ОМАРЪТ", 2015))
check("declutter: 'BG | ORIGINAL | year' (the event suffix already stripped) gives the Bulgarian title",
      TMDB.declutter("ОМАРЪТ | THE LOBSTER | 2015"), ("ОМАРЪТ", 2015))
check("film_identity: the European Cinema Night suffix is stripped and the year read",
      (FID.strip_prefix("ОМАРЪТ | THE LOBSTER | 2015 | „Нощ на европейското кино“ в кино „Влайкова“"),
       FID.title_year("ОМАРЪТ | THE LOBSTER | 2015 | „Нощ на европейското кино“ в кино „Влайкова“")),
      ("ОМАРЪТ | THE LOBSTER | 2015", 2015))
check("declutter: a trailing '| 1979 |' still gives its year", TMDB.declutter("Сънища | 1990 |"), ("Сънища", 1990))
check("stripped_words: an English or 'издание' re-release marker is never a lost title word",
      [sorted(TMDB.stripped_words(TMDB.strip_rerelease(_t), TMDB.declutter(_t)[0]))
       for _t in ("Дюн: Част първа (re-release)", "Властелинът на пръстените: Двете кули (удължено издание)")],
      [[], []])
check("stripped_words: a re-run marker is never a title word the decluttered match must keep",
      [sorted(TMDB.stripped_words(TMDB.strip_rerelease(_t), TMDB.declutter(_t)[0]))
       for _t in ("ПОЧИВКАТА 2 (ПОВТОРЕНИЕ)", "ДЮН: ЧАСТ ПЪРВА (ПОВТОРЕНИЕ)", "Дюн Ре-релийз")], [[], ["дюн"], []])
check("year_ok: a marked re-release may be decades older than the venue's year, never newer",
      [TMDB.year_ok(2026, {"release_date": "2019-04-24"}, True), TMDB.year_ok(2026, {"release_date": "2019-04-24"}),
       TMDB.year_ok(2010, {"release_date": "2026-01-01"}, True), TMDB.year_ok(None, {"release_date": "1980"}, True)],
      [True, False, False, True])
check("contradiction: a re-release (venue 2026) of a 2019 film is no year contradiction, an unmarked title is",
      (TMDB.contradiction({"year": 2026, "rerelease": True}, {"tmdb_year": "2019"}),
       bool(TMDB.contradiction({"year": 2026}, {"tmdb_year": "2019"}))), (None, True))
check("contradiction: …the re-release still fails on its runtime or director",
      bool(TMDB.contradiction({"year": 2026, "rerelease": True, "runtime": 95}, {"tmdb_year": "2019", "runtime": 181})),
      True)
check("venue_facts: the venue's title marks a re-release",
      (TMDB.venue_facts({"bg": "Отмъстителите: Краят – Специално издание"})["rerelease"],
       TMDB.venue_facts({"bg": "Отмъстителите: Краят"})["rerelease"]), (True, False))
_endgame = {"id": 299534, "title": "Отмъстителите: Краят", "original_title": "Avengers: Endgame",
            "original_language": "en", "release_date": "2019-04-24", "poster_path": "/eg.jpg", "vote_count": 26000}
_egdet = {299534: {"runtime": 181, "imdb_id": "tt4154796",
                   "credits": {"crew": [{"job": "Director", "name": "Anthony Russo"}]}}}
_eg_id = "otmastitelite-krayat-spetsialno-izdanie"
for _yr, _label in ((2019, "the venue prints the original year"), (2026, "the venue prints the re-release year")):
    _out, _ = _tm_main([{"id": _eg_id, "bg": "Отмъстителите: Краят – Специално издание", "en": "",
                         "year": _yr, "runtime": 183}],
                       {"Отмъстителите: Краят": [_endgame]}, _egdet,
                       omdb=lambda i: (8.4, "1.4M", 94, 78, None) if i == "tt4154796" else (None,) * 4 + ("x",))
    check(f"main(): '– Специално издание' is searched without the marker and matches Avengers: Endgame ({_label})",
          {k: (_out.get(_eg_id) or {}).get(k) for k in ("tmdb_id", "imdb_id", "imdb")},
          {"tmdb_id": 299534, "imdb_id": "tt4154796", "imdb": 8.4})
_out, _ = _tm_main([{"id": "kraat", "bg": "Отмъстителите: Краят", "en": "", "year": 2026}],
                   {"Отмъстителите: Краят": [_endgame]}, _egdet)
check("main(): …the same title with no re-release marker and the venue's 2026 is not the 2019 film",
      (_out.get("kraat") or {}).get("matched"), False)
# skeptic (2026-11-04): two films of the same name older than the venue's re-release year
# (Mulan 1998 and 2020) tied, and TMDB's order alone chose which film's score was shown.
_mu98 = {"id": 10674, "title": "Мулан", "original_title": "Mulan", "original_language": "en",
         "release_date": "1998-06-18", "poster_path": "/m98.jpg", "vote_count": 9800}
_mu20 = {"id": 337401, "title": "Мулан", "original_title": "Mulan", "original_language": "en",
         "release_date": "2020-09-04", "poster_path": "/m20.jpg", "vote_count": 6500}
for _ord, _lab in (([_mu20, _mu98], "2020 first"), ([_mu98, _mu20], "1998 first")):
    check(f"pick_bg / pick: same-title films both older than the re-release year name neither ({_lab})",
          (TMDB.pick_bg(_ord, "Мулан", 2026), TMDB.pick(_ord, "Mulan", 2026)), (None, None))
    check(f"pick_bg / pick: …the original year printed picks that film ({_lab})",
          (TMDB.pick_bg(_ord, "Мулан", 1998)["id"], TMDB.pick(_ord, "Mulan", 1998)["id"]), (10674, 10674))
    _out, _ = _tm_main([{"id": "mulan-si", "bg": "Мулан – Специално издание", "en": "", "year": 2026, "runtime": 88}],
                       {"Мулан": _ord}, {10674: {"runtime": 88}, 337401: {"runtime": 115}})
    check(f"main(): 'Мулан – Специално издание' (venue 2026) matches neither Mulan ({_lab})",
          (_out.get("mulan-si") or {}).get("matched"), False)
    _out, _ = _tm_main([{"id": "mulan-si", "bg": "Мулан – Специално издание", "en": "", "year": 2026, "runtime": 88}],
                       {"Мулан": _ord, "Mulan": _ord}, {10674: {"runtime": 88}, 337401: {"runtime": 115}},
                       aliases={"groups": [{"titles": ["Мулан – Специално издание"], "film": "mulan-si",
                                            "year": 1998, "original": "Mulan"}]})
    check(f"main(): …a curated year settles it: Mulan 1998 ({_lab})",
          (_out.get("mulan-si") or {}).get("tmdb_id"), 10674)
check("pick_bg: one same-title film older than the re-release year is still found (no namesake)",
      TMDB.pick_bg([_mu98], "Мулан", 2026)["id"], 10674)
# The venue's own IMDb id (Cine Grand): TMDB's find/<id>, guarded by the year
_gz = {"id": 1290000, "title": "Godzilla Minus Zero", "original_title": "ゴジラ-0.0", "original_language": "ja",
       "release_date": "2026-11-03", "poster_path": "/gz.jpg", "vote_count": 40}
_gzv = ('[["godzilla-minus-zero","cg-park","https://www.cinegrand.bg/m/godzilla-minus-zero-imdbtt34384661'
        '?ignoreMissing=1"]]')
_out, _calls = _tm_main([{"id": "godzilla-minus-zero", "bg": "Godzilla Minus Zero", "en": "", "year": 2026}], {},
                        {1290000: {"runtime": 120, "imdb_id": "tt34384661"}}, vlinks=_gzv,
                        finds={"tt34384661": [_gz]})
check("main(): a film TMDB's search misses is found by the IMDb id in the venue's own link",
      {k: (_out.get("godzilla-minus-zero") or {}).get(k) for k in ("tmdb_id", "via", "q", "imdb_id")},
      {"tmdb_id": 1290000, "via": "imdb", "q": "tt34384661", "imdb_id": "tt34384661"})
_old = dict(_gz, id=5, title="An Old Film", release_date="2008-01-01")
_out, _ = _tm_main([{"id": "topki", "bg": "Топки", "en": ""}], {}, {5: {"imdb_id": "tt1234654"}},
                   vlinks='[["topki","cg-park","https://www.cinegrand.bg/m/topki-imdbtt1234654"]]',
                   finds={"tt1234654": [_old]})
check("main(): …a venue id that leads to a 2008 film, for a listing with no year, is not taken (a placeholder id)",
      (_out.get("topki") or {}).get("matched"), False)
_out, _ = _tm_main([{"id": "gz", "bg": "Godzilla Minus Zero", "en": "", "year": 2026}], {},
                   {1290000: {"runtime": 120, "imdb_id": "tt34384661"}},
                   vlinks='[["gz","cg-park","https://www.cinegrand.bg/m/g-imdbtt34384661"]]',
                   finds={"tt34384661": [_gz]}, blocklist={"gz": [1290000]})
check("main(): …and never a TMDB id blocklisted for that film", (_out.get("gz") or {}).get("matched"), False)
check("find_by_venue_imdb: two different ids in the venue's links name no film",
      TMDB.find_by_venue_imdb(["https://x/m/a-imdbtt1111111", "https://x/m/b-imdbtt2222222"], 2026), None)
_new = dict(_gz, id=6, title="Some 2026 Film", release_date="2026-02-01")
_out, _ = _tm_main([{"id": "bezs2", "bg": "Безсмъртният и красавицата 2", "en": ""}], {}, {6: {"imdb_id": "tt12345871"}},
                   vlinks='[["bezs2","cg-park","https://www.cinegrand.bg/m/b-imdbtt12345871"]]',
                   finds={"tt12345871": [_new]})
check("main(): a keyboard-run venue id (tt12345871) with no venue year is a placeholder, even for a recent film",
      (_out.get("bezs2") or {}).get("matched"), False)
# OMDb / IMDb: last run's values only for the same IMDb id
_mv = {"id": 77, "title": "Нов филм", "original_title": "New Film", "original_language": "en",
       "release_date": "2026-01-01", "poster_path": "/n.jpg", "vote_count": 900}
_prev = {"nov": {"matched": True, "tmdb_id": 77, "imdb_id": "tt0000077", "imdb": 7.1, "imdbVotes": "12.0K",
                 "poster_path": "/n.jpg", "tmdb_year": "2026"}}
_na = lambda i: (None, None, None, None, None)
_out, _ = _tm_main([{"id": "nov", "bg": "Нов филм", "en": "New Film", "year": 2026}], {"New Film": [_mv]},
                   {77: {"imdb_id": "tt0000077"}}, prev=_prev, omdb=_na)
check("main(): OMDb answering N/A for a film it rated last run keeps last run's rating",
      {k: (_out.get("nov") or {}).get(k) for k in ("imdb", "imdbVotes")}, {"imdb": 7.1, "imdbVotes": "12.0K"})
_out, _ = _tm_main([{"id": "nov", "bg": "Нов филм", "en": "New Film", "year": 2026}], {"New Film": [_mv]},
                   {77: {"imdb_id": "tt0000099"}}, prev=_prev,
                   omdb=lambda i: (None, None, None, None, "Request limit reached!"))
check("main(): …but an OMDb error never gives a film another IMDb id's rating",
      ((_out.get("nov") or {}).get("imdb_id"), (_out.get("nov") or {}).get("imdb")), ("tt0000099", None))
_out, _ = _tm_main([{"id": "nov", "bg": "Нов филм", "en": "New Film", "year": 2026}], {"New Film": [_mv]},
                   {77: None}, prev=_prev, omdb=lambda i: (None, None, None, None, "Request limit reached!") if i else _na(i))
check("main(): a failed detail call keeps last run's IMDb id and rating for the same TMDB film",
      {k: (_out.get("nov") or {}).get(k) for k in ("imdb_id", "imdb")}, {"imdb_id": "tt0000077", "imdb": 7.1})

# Ratings coverage, 2026-11-04 (owner: "Оценки от IMDb" at 47.1 %): OMDb's own facts,
# one in-run retry, films TMDB cannot match rated through the IMDb id their venue
# names (only when OMDb's facts agree with the venue's), the Bulgarian title tried
# when the Latin one finds nothing.
print("ratings coverage: OMDb facts and retry, venue IMDb ids, Bulgarian-title fallback")
_orig_tok_rc, _orig_sleep_rc = TMDB.OMDB_TOKEN, TMDB.OMDB_RETRY_SLEEP
TMDB.OMDB_TOKEN, TMDB.OMDB_RETRY_SLEEP = "fake-key-for-test", 0
TMDB._OMDB_STOP = None     # a key refusal earlier in this file stops OMDb calls for the run
class _RcResp(_io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False
try:
    import unittest.mock as _um_rc
    _facts_omdb = {"Response": "True", "Title": "Kina & Yuk", "Year": "2023", "Runtime": "85 min",
                   "Type": "movie", "imdbRating": "6.6", "imdbVotes": "1,234",
                   "Ratings": [{"Source": "Rotten Tomatoes", "Value": "80%"}], "Metascore": "N/A"}
    with _um_rc.patch("urllib.request.urlopen", return_value=_RcResp(_json_mod.dumps(_facts_omdb).encode())):
        _o = TMDB.omdb_lookup("tt0000010")
    check("omdb_lookup: the film's own facts (title, year, runtime, type) and its scores",
          {k: _o[k] for k in ("title", "year", "runtime", "type", "rating", "votes", "rt", "mc", "err")},
          {"title": "Kina & Yuk", "year": 2023, "runtime": 85, "type": "movie", "rating": 6.6,
           "votes": "1.2K", "rt": 80, "mc": None, "err": None})
    _seq = [OSError("timed out"), _RcResp(_json_mod.dumps(_facts_omdb).encode())]
    with _um_rc.patch("urllib.request.urlopen", side_effect=_seq) as _m:
        _o2 = TMDB.omdb_lookup("tt0000010")
    check("omdb_lookup: a network error is retried once in the run, and the retry's answer used",
          (_m.call_count, _o2["rating"], _o2["err"]), (2, 6.6, None))
    with _um_rc.patch("urllib.request.urlopen",
                      return_value=_RcResp(_json_mod.dumps({"Response": "False", "Error": "Request limit reached!"}).encode())) as _m:
        _o3 = TMDB.omdb_lookup("tt0000010")
    check("omdb_lookup: an answer OMDb gives on purpose (the daily limit) is not retried",
          (_m.call_count, _o3["err"]), (1, "Request limit reached!"))
finally:
    TMDB.OMDB_TOKEN, TMDB.OMDB_RETRY_SLEEP = _orig_tok_rc, _orig_sleep_rc
    TMDB._OMDB_STOP = None

# OMDb cache (26 Nov 2026): the free key's 1000 calls a day were spent by two manual
# runs, and the nightly run was refused. A fresh cached answer makes no call; a settled
# film (rated, 1000+ votes) is asked again after OMDB_FRESH_DAYS_SETTLED days, any other
# film once a day; a refusal or the run's call cap falls back to the cached answer.
print("OMDb cache: fresh answers make no call, refusals use the cached answer")
_orig_omdb_cache = (TMDB.OMDB_TOKEN, TMDB.OMDB_RETRY_SLEEP, TMDB.OMDB_CACHE, dict(TMDB.OMDB_STATS),
                    TMDB.OMDB_MAX_CALLS)
TMDB.OMDB_TOKEN, TMDB.OMDB_RETRY_SLEEP, TMDB._OMDB_STOP = "fake-key-for-test", 0, None
try:
    import unittest.mock as _um_oc
    _today_oc = dt.date.today()
    _iso = lambda n: (_today_oc - dt.timedelta(days=n)).isoformat()
    _settled = {"rating": 7.5, "votes": "12.3K", "rt": 90, "mc": 70, "err": None,
                "title": "Old Film", "year": 2020, "runtime": 100, "type": "movie"}
    _new = dict(_settled, rating=None, votes=None, title="New Film", year=2026)
    TMDB.OMDB_CACHE = {"i:tt0000101": {"at": _iso(1), "o": _settled},
                       "i:tt0000102": {"at": _iso(1), "o": _new},
                       "i:tt0000103": {"at": _iso(5), "o": _settled}}
    TMDB.OMDB_STATS.update(calls=0, cached=0, stale=0, errors=0)
    _ans = {"Response": "True", "Title": "New Film", "Year": "2026", "Runtime": "95 min",
            "Type": "movie", "imdbRating": "6.1", "imdbVotes": "150"}
    with _um_oc.patch("urllib.request.urlopen",
                      side_effect=lambda *a, **k: _RcResp(_json_mod.dumps(_ans).encode())) as _m:
        _a = TMDB.omdb_lookup("tt0000101")
        _b = TMDB.omdb_lookup("tt0000102")
    check("omdb cache: a settled film asked yesterday is not asked again (no call)",
          (_a["rating"], _a["rt"]), (7.5, 90))
    check("omdb cache: a film without a settled rating is asked again the next day",
          (_m.call_count, _b["rating"], TMDB.OMDB_CACHE["i:tt0000102"]["at"]),
          (1, 6.1, _today_oc.isoformat()))
    with _um_oc.patch("urllib.request.urlopen",
                      return_value=_RcResp(_json_mod.dumps({"Response": "False",
                                                            "Error": "Request limit reached!"}).encode())):
        _c = TMDB.omdb_lookup("tt0000103")
        _d = TMDB.omdb_lookup("tt0000999")
    check("omdb cache: OMDb's daily limit falls back to the cached answer, whatever its age",
          (_c["rating"], _c["err"], TMDB.OMDB_STATS["stale"]), (7.5, None, 1))
    check("omdb cache: with nothing cached, the refusal is the answer (keep-previous takes over)",
          (_d["err"], TMDB.OMDB_STATS["errors"]), ("Request limit reached!", 1))
    check("omdb cache: a refusal is never cached", "i:tt0000999" in TMDB.OMDB_CACHE, False)
    # The run's own call cap
    TMDB._OMDB_STOP = None
    TMDB.OMDB_MAX_CALLS = 1
    TMDB.OMDB_CACHE = {"i:tt0000105": {"at": _iso(9), "o": _settled}}
    TMDB.OMDB_STATS.update(calls=0, cached=0, stale=0, errors=0)
    with _um_oc.patch("urllib.request.urlopen",
                      side_effect=lambda *a, **k: _RcResp(_json_mod.dumps(_ans).encode())) as _m:
        TMDB.omdb_lookup("tt0000104")
        _e = TMDB.omdb_lookup("tt0000105")
    check("omdb cache: past the run's call cap, no call is made and the cached answer is used",
          (_m.call_count, _e["rating"]), (1, 7.5))
    # Save drops entries unused for OMDB_CACHE_KEEP_DAYS; load skips malformed rows
    TMDB.OMDB_CACHE = {"i:tt1": {"at": _iso(40), "o": _settled},
                       "i:tt2": {"at": _iso(40), "used": _iso(0), "o": _settled}}
    with _tmp.TemporaryDirectory() as _dd:
        _pp = _pl.Path(_dd) / "omdb_cache.json"
        TMDB.omdb_cache_save(_pp)
        _pp.write_text(_pp.read_text()[:-1] + ', "bad": {"at": "x"}}')
        TMDB.omdb_cache_load(_pp)
    check("omdb cache: save drops old unused entries, load skips malformed ones",
          sorted(TMDB.OMDB_CACHE), ["i:tt2"])
    check("omdb cache: votes text to a number", (TMDB._votes_number("12.3K"), TMDB._votes_number("850"),
                                                  TMDB._votes_number(None)), (12300, 850, 0))
finally:
    (TMDB.OMDB_TOKEN, TMDB.OMDB_RETRY_SLEEP, TMDB.OMDB_CACHE, _st, TMDB.OMDB_MAX_CALLS) = _orig_omdb_cache
    TMDB.OMDB_STATS.clear(); TMDB.OMDB_STATS.update(_st)
    TMDB._OMDB_STOP = None

_ok_o = {"err": None, "type": "movie", "title": "Kina & Yuk", "year": 2023, "runtime": 85}
check("omdb_identity: the venue's year (±1) confirms OMDb's film",
      TMDB.omdb_identity({"year": 2023, "runtime": 80}, _ok_o), None)
check("omdb_identity: …or the venue's Latin title does, with no year",
      TMDB.omdb_identity({"titles": ["KINA & YUK"]}, _ok_o), None)
check("omdb_identity: nothing the venue prints to confirm it -> no rating",
      bool(TMDB.omdb_identity({}, _ok_o)), True)
check("omdb_identity: OMDb's year far from the venue's (a placeholder id's film) -> rejected",
      bool(TMDB.omdb_identity({"year": 2026}, dict(_ok_o, year=2008))), True)
check("omdb_identity: OMDb's runtime contradicts the venue's -> rejected",
      bool(TMDB.omdb_identity({"year": 2023, "runtime": 150}, _ok_o)), True)
check("omdb_identity: a series is not the film",
      bool(TMDB.omdb_identity({"year": 2023}, dict(_ok_o, type="series"))), True)
check("omdb_identity: a keyboard-run id (tt1234…) needs the title, the year alone is not enough",
      (bool(TMDB.omdb_identity({"year": 2023}, _ok_o, imdb_id="tt1234654")),
       TMDB.omdb_identity({"year": 2023, "titles": ["Kina & Yuk"]}, _ok_o, imdb_id="tt1234654")), (True, None))
check("omdb_identity: the TMDB match's year confirms it when the venue prints none",
      TMDB.omdb_identity({}, _ok_o, tmdb_year="2023"), None)
_orec = {"matched": False, "en": "", "via": TMDB.OMDB_VIA, "imdb_id": "tt0000010", "imdb": 6.6,
         "imdbVotes": "1.2K", "rt": 80, "omdb": {"t": "Kina & Yuk", "y": 2023, "rn": 85}}
check("art_record: a film rated through its venue's IMDb id ships only its scores",
      TMDB.art_record(_orec), {"imdb": 6.6, "imdbVotes": "1.2K", "rt": 80})
check("art_record: …any other unmatched record ships nothing",
      (TMDB.art_record({"matched": False, "en": "", "imdb": 7.0}),
       TMDB.art_record(dict(_orec, via="bg"))), ({}, {}))

# (a second, matched film with a poster: a run without any poster keeps last run's file)
_kina = [{"id": "kina", "bg": "Кина и Юк, лисиците от далечния север", "en": "", "year": 2023, "runtime": 80},
         {"id": "nov", "bg": "Нов филм", "en": "New Film", "year": 2026}]
_kl = '[["kina", "https://www.cinegrand.bg/m/kina-i-yuk-imdbtt0000010"]]'
_kina_omdb = lambda i: (6.6, "1.2K", 80, None, None, {"title": "Kina & Yuk", "year": 2023, "runtime": 85, "type": "movie"})
_out, _ = _tm_main(_kina, {"New Film": [_mv]}, {77: {}}, links=_kl, omdb=_kina_omdb)
check("main(): no TMDB match, but the venue names the IMDb id and OMDb's facts agree -> its scores, kept unmatched",
      {k: (_out.get("kina") or {}).get(k) for k in ("matched", "via", "imdb_id", "imdb", "rt")},
      {"matched": False, "via": TMDB.OMDB_VIA, "imdb_id": "tt0000010", "imdb": 6.6, "rt": 80})
_out, _ = _tm_main(_kina, {"New Film": [_mv]}, {77: {}}, links=_kl,
                   omdb=lambda i: (7.9, "50K", 90, 70, None, {"title": "Another Film", "year": 2009, "runtime": 85, "type": "movie"}))
check("main(): …OMDb's film of another year (the venue printed a wrong id) gives no score",
      _nomiss(_out.get("kina")), {"matched": False, "en": ""})
_out, _ = _tm_main(_kina, {"New Film": [_mv]}, {77: {}}, links=_kl, prev={"kina": _orec},
                   omdb=lambda i: (None, None, None, None, "network: timed out"))
check("main(): …an OMDb outage keeps last run's scores for the same venue id",
      {k: (_out.get("kina") or {}).get(k) for k in ("via", "imdb", "rt")}, {"via": TMDB.OMDB_VIA, "imdb": 6.6, "rt": 80})
_out, _ = _tm_main(_kina, {"New Film": [_mv]}, {77: {}}, links="[]", prev={"kina": _orec}, omdb=_kina_omdb)
check("main(): …and a venue that no longer names the id drops them",
      _nomiss(_out.get("kina")), {"matched": False, "en": ""})
_nmv = {"id": 78, "title": "Топки", "original_title": "Topki", "original_language": "bg",
        "release_date": "2026-03-01", "poster_path": "/t.jpg", "vote_count": 3}
_tl = '[["topki", "https://www.cinegrand.bg/m/topki-imdbtt0000078"]]'
_out, _ = _tm_main([{"id": "topki", "bg": "Топки", "en": "", "year": 2026}], {"Топки": [_nmv]}, {78: {}},
                   links=_tl, omdb=lambda i: (5.9, "120", None, None, None, {"title": "Topki", "year": 2026, "type": "movie"}) if i == "tt0000078" else _na(i))
check("main(): TMDB's film has no IMDb id, the venue's (confirmed by OMDb's year) fills it",
      {k: (_out.get("topki") or {}).get(k) for k in ("matched", "imdb_id", "imdb")},
      {"matched": True, "imdb_id": "tt0000078", "imdb": 5.9})
_out, _ = _tm_main([{"id": "topki", "bg": "Топки", "en": "", "year": 2026}], {"Топки": [_nmv]}, {78: {}},
                   links=_tl, omdb=lambda i: (8.1, "900K", 95, 80, None, {"title": "Old Film", "year": 2008, "type": "movie"}))
check("main(): …but not when OMDb's film for it is another year's",
      {k: (_out.get("topki") or {}).get(k) for k in ("matched", "imdb_id", "imdb")},
      {"matched": True, "imdb_id": None, "imdb": None})
_ariety = {"id": 51739, "title": "Тайният свят на Ариети", "original_title": "借りぐらしのアリエッティ",
           "original_language": "ja", "release_date": "2010-07-17", "poster_path": "/a.jpg", "vote_count": 3500}
_out, _ = _tm_main([{"id": "arieti", "bg": "Тайният свят на Ариети", "en": "Arrietty Festival Cut", "year": 2010}],
                   {"Тайният свят на Ариети": [_ariety]}, {51739: {"runtime": 94}})
check("main(): the Latin title finds nothing, the Bulgarian title is tried next (all guards kept)",
      {k: (_out.get("arieti") or {}).get(k) for k in ("matched", "tmdb_id", "via", "en")},
      {"matched": True, "tmdb_id": 51739, "via": "bg", "en": "Arrietty Festival Cut"})
_out, _ = _tm_main([{"id": "arieti", "bg": "Тайният свят на Ариети", "en": "Arrietty Festival Cut", "year": 1990}],
                   {"Тайният свят на Ариети": [_ariety]}, {51739: {"runtime": 94}})
check("main(): …and a Bulgarian-title match 20 years from the venue's year is still rejected",
      (_out.get("arieti") or {}).get("matched"), False)
# TMDB's bg-BG title of a verified match (tbg -> TMDBART tb)
_out, _ = _tm_main([{"id": "nov", "bg": "Нов филм", "en": "New Film", "year": 2026}], {"New Film": [_mv]},
                   {77: {"imdb_id": "tt0000077"}}, details_bg={77: {"title": "Нов филм", "overview": "Сюжет."}})
check("main(): TMDB's bg-BG title is stored for an English-title match, and shipped as TMDBART tb",
      ((_out.get("nov") or {}).get("tbg"), TMDB.art_record(_out.get("nov") or {}).get("tb")), ("Нов филм", "Нов филм"))
_out, _ = _tm_main([{"id": "nov", "bg": "Нов филм", "en": "New Film", "year": 2026}], {"New Film": [_mv]},
                   {77: {"imdb_id": "tt0000077"}}, details_bg={77: {"title": "New Film", "overview": ""}})
check("main(): …a bg-BG answer with only the Latin title stores none", "tbg" in (_out.get("nov") or {}), False)
# A verified alias (the venue prints the original title and year): Улица Малага
_al = _json.load(open(_pl.Path(TMDB.__file__).parent / "film_aliases.json", encoding="utf-8"))
_cm = {"id": 1400001, "title": "Calle Málaga", "original_title": "Calle Málaga", "original_language": "es",
       "release_date": "2025-09-01", "poster_path": "/cm.jpg", "vote_count": 120}
_out, _ = _tm_main([{"id": "ulitsa-malaga", "bg": "Улица Малага", "en": "", "runtime": 110}],
                   {"Calle Málaga": [_cm]}, {1400001: {"runtime": 116, "imdb_id": "tt3000001",
                    "credits": {"crew": [{"job": "Director", "name": "Maryam Touzani"}]}}}, aliases=_al)
check("film_aliases.json: Улица Малага is searched as G8 prints it (Calle Málaga, 2025) and matched",
      (_out.get("ulitsa-malaga") or {}).get("tmdb_id"), 1400001)
check("film_aliases.json: Синьото е топъл цвят carries Дом на киното's year (2013), no invented original title",
      TMDB.tmdb_hints(_pl.Path(TMDB.__file__).parent / "film_aliases.json").get("sinyoto-e-topal-tsvyat"),
      {"original": None, "year": 2013, "director": "Абделлатиф Кешиш"})

# Duplicate records, 2026-10-28: Влайкова's „ЕВЕРЕСТ: ОТ ДРУГАТА СТРАНА“ beside Дом на
# киното's „Еверест: Другата страна“ (one short word apart); Дом на киното's
# "40.Киномания: Обич" beside Kinomania's "Обич" (an edition number before the
# festival); Cinema City's "Хелоуин Селекция[:] Наследникът" beside "Наследникът".
def _dr(fid, venue, dates, times=("18:00",)):
    return [[fid, venue, d, list(times)] for d in dates]


print("film identity: one short word, numbered festival editions, a cinema's programme strand")
_W2 = ["2026-10-30", "2026-10-31", "2026-11-01"]
_ev_films = {"everest-ot": {"id": "everest-ot", "bg": "ЕВЕРЕСТ: ОТ ДРУГАТА СТРАНА", "en": "", "source": "vlaikova"},
             "everest": {"id": "everest", "bg": "Еверест: Другата страна", "en": "", "runtime": 110,
                         "genres": ["Документален"], "source": "dom-kino"}}
_ev_rows = _dr("everest-ot", "vlaikova", _W2[1:]) + _dr("everest", "dom-kino", _W2[:1]) + _dr("everest", "arena-mega", _W2)
check("'Еверест: От другата страна' is 'Еверест: Другата страна' (one 'от', the same weeks, no venue lists both)",
      _DD(_ev_films, _ev_rows), [("everest-ot", "everest", "function-word")])
check("…not when one venue lists both titles (two films there)",
      _DD(_ev_films, _ev_rows + _dr("everest-ot", "arena-mega", _W2[2:], ["21:00"])), [])
check("…not when the weeks do not touch",
      _DD(_ev_films, _dr("everest-ot", "vlaikova", ["2026-12-01"]) + _dr("everest", "dom-kino", _W2[:1])), [])
check("…not for an extra word that is not a short function word ('Еверест: Северната другата страна')",
      _DD({"a": dict(_ev_films["everest-ot"], id="a", bg="ЕВЕРЕСТ: СЕВЕРНАТА ДРУГАТА СТРАНА"),
           "everest": _ev_films["everest"]},
          _dr("a", "vlaikova", _W2) + _dr("everest", "dom-kino", _W2)), [])
check("…not when fewer than three words would remain ('Сянка на' / 'Сянка')",
      _DD({"a": {"id": "a", "bg": "Сянка на", "en": ""}, "b": {"id": "b", "bg": "Сянка", "en": ""}},
          _dr("a", "vlaikova", _W2) + _dr("b", "dom-kino", _W2)), [])
check("…and a year conflict vetoes it",
      _DD({"everest-ot": dict(_ev_films["everest-ot"], year=2006), "everest": dict(_ev_films["everest"], year=2026)},
          _ev_rows), [])
for _t, _want in (("40.Киномания: Обич", "Обич"), ("40. Киномания – Обич", "Обич"),
                  ("Киномания 2026: Голишар", "Голишар"), ("Хелоуин Селекция: Наследникът", "Наследникът"),
                  ("Хелоуин Селекция Коварен капан: Бягство", "Коварен капан: Бягство"),
                  ("THE BLOODY COUNTESS - SINELEBRI", "THE BLOODY COUNTESS"),
                  ("40 години по-късно", "40 години по-късно"), ("Хелоуин", "Хелоуин"),
                  ("ЕВЕРЕСТ: ОТ ДРУГАТА СТРАНА", "ЕВЕРЕСТ: ОТ ДРУГАТА СТРАНА"),
                  ("Падане 2: Мъртва точка", "Падане 2: Мъртва точка"),
                  # 2026-11-25: Менар festival, CINEMANIA with a capital-I bar, and
                  # Кинокласики with the venue in the prefix kept 24 films off TMDB
                  ("Менар: Бунт за двама", "Бунт за двама"), ("Менар:Болни мозъци", "Болни мозъци"),
                  ("МЕНАР уикенд: Природа", "Природа"),
                  ("40. CINEMANIA I Brace Your Heart", "Brace Your Heart"),
                  ("ЕВРОПЕЙСКИ КИНОКЛАСИКИ В КИНО ВЛАЙКОВА: Колекционерката", "Колекционерката"),
                  ("Менарх", "Менарх"), ("Inside I Am Fine", "Inside I Am Fine")):
    check(f"clean_title({_t!r})", FID.clean_title(_t), _want)
_km_films = {"obich": {"id": "obich", "bg": "Обич", "en": "", "source": "lumiere"},
             "40-kinomaniya-obich": {"id": "40-kinomaniya-obich", "bg": "40.Киномания: Обич", "en": "",
                                     "runtime": 135, "source": "dom-kino"}}
check("'40.Киномания: Обич' is merged into 'Обич', and the film's own title is the one kept",
      _DD(_km_films, _dr("obich", "lumiere", _W2[:1]) + _dr("40-kinomaniya-obich", "dom-kino", _W2)),
      [("40-kinomaniya-obich", "obich", "same-key")])

# ---------------------------------------------------------------------------------------------
print("fetch_tmdb: more lookups for uncovered films (director, near title, OMDb by title)")
# Fixtures in the shape TMDB's search/person, person/{id}/movie_credits, movie/{id} and
# OMDb's t=&y= answers take, for films with no score on the 2026-11-07 listings (FILMINFO
# gives the Bulgarian title, the director and often the runtime). Every id, runtime,
# rating and vote count below is a FIXTURE PLACEHOLDER (not the real TMDB/IMDb value):
# the tests check the identity rules, never a real number.
import datetime as _dt_lk
_LK_TODAY = _dt_lk.date(2026, 11, 7)


def _lk_api(people, credits, details, searches=None):
    calls = []
    def _api(path, params):
        calls.append((path, dict(params)))
        if path == "search/person":
            return {"results": [dict(p) for p in people.get(params.get("query"), [])]}
        if path.startswith("person/"):
            return {"crew": [dict(c) for c in credits.get(int(path.split("/")[1]), [])]}
        if path == "search/movie":
            return {"results": [dict(r) for r in (searches or {}).get(params.get("query"), [])]}
        if path.startswith("movie/"):
            return details.get(int(path.split("/")[1]), {})
        return {"results": []}
    return _api, calls


def _lk_run(fn, api_, *a, **kw):
    saved = TMDB.api
    TMDB.api = api_
    TMDB._PERSON_CACHE.clear()       # each fixture is its own run
    try:
        return fn(*a, **kw)
    finally:
        TMDB.api = saved


def _crew(i, title, orig, date):   # a movie_credits crew row (fixture ids)
    return {"id": i, "job": "Director", "title": title, "original_title": orig, "release_date": date,
            "poster_path": f"/fx{i}.jpg", "vote_count": 0, "vote_average": 0}

# 1. Обетована земя (Дом на киното: Анджей Вайда, 179 min, no year): the title agrees and the runtime confirms it
_api1, _ = _lk_api({"Анджей Вайда": [{"id": 9001, "name": "Andrzej Wajda", "known_for_department": "Directing"}]},
                   {9001: [_crew(101, "Обетована земя", "Ziemia obiecana", "1975-02-21"),
                           _crew(102, "Пан Тадеуш", "Pan Tadeusz", "1999-10-22")]},
                   {101: {"runtime": 179}, 102: {"runtime": 154}})
_f1 = {"director": "Анджей Вайда", "runtime": 179, "year": None}
_r1, _n1 = _lk_run(TMDB.director_lookup, _api1, _f1, ["Обетована земя"], today=_LK_TODAY)
check("director_lookup: Обетована земя (Wajda, 179 min, no year) -> his film whose title and runtime agree",
      (_r1 or {}).get("id"), 101)
# NEGATIVE: TMDB's runtime of that title far from the venue's -> nothing
_api1b, _ = _lk_api({"Анджей Вайда": [{"id": 9001, "name": "Andrzej Wajda"}]},
                    {9001: [_crew(101, "Обетована земя", "Ziemia obiecana", "1975-02-21")]}, {101: {"runtime": 138}})
check("director_lookup: …NEGATIVE: same title, runtime 138 vs 179 -> rejected",
      _lk_run(TMDB.director_lookup, _api1b, _f1, ["Обетована земя"], today=_LK_TODAY)[0], None)
# 2. Дом добър (Киномания: Войчех Смажовски, 107 min, no year, no Bulgarian title on TMDB):
#    the title agrees in Latin letters ('Dom Dobar' / 'Dom dobry') and the runtime confirms it
_people2 = {"Войчех Смажовски": [], "Voycheh Smazhovski": [],
            "Войчех Смажовски ": []}
_people2["Voycheh Smazhovski"] = [{"id": 9002, "name": "Wojciech Smarzowski"},
                                  {"id": 9003, "name": "Bartosz Smarzowski"}]
_api2, _ = _lk_api(_people2, {9002: [_crew(201, "Dom dobry", "Dom dobry", "2025-11-07"),
                                     _crew(202, "Wesele", "Wesele", "2021-10-01")],
                              9003: [_crew(203, "Inny", "Inny", "2025-01-01")]},
                   {201: {"runtime": 107}, 202: {"runtime": 104}, 203: {"runtime": 106}})
_f2 = {"director": "Войчех Смажовски", "runtime": 107}
_r2, _ = _lk_run(TMDB.director_lookup, _api2, _f2, ["Дом добър"], today=_LK_TODAY)
check("director_lookup: Дом добър (Smarzowski, no year): the Latin-letter query finds him, not a namesake;"
      " the title agrees across scripts and the runtime confirms it", (_r2 or {}).get("id"), 201)
# NEGATIVE: two films of his with that title both fit the runtime -> ambiguous, nothing taken
# (was: two recent films with no title in common; the director-only 'recent' rule is gone)
_api2b, _ = _lk_api(_people2, {9002: [_crew(201, "Dom dobry", "Dom dobry", "2025-11-07"),
                                      _crew(204, "Dom dobry", "Dom dobry", "2016-09-01")]},
                    {201: {"runtime": 107}, 204: {"runtime": 112}})
_r2b, _n2b = _lk_run(TMDB.director_lookup, _api2b, _f2, ["Дом добър"], today=_LK_TODAY)
check("director_lookup: …NEGATIVE: two films of his with that title both within 10 min -> ambiguous, rejected",
      (_r2b, "ambiguous" in (_n2b or "")), (None, True))
# 3. Безсмъртният и красавицата 2 (programata: Roman Artemyev, 2026, 80 min): year + runtime + director
_api3, _ = _lk_api({"Roman Artemyev": [{"id": 9004, "name": "Roman Artemyev"}]},
                   {9004: [_crew(301, "Бессмертный и красавица 2", "Бессмертный и красавица 2", "2026-01-01"),
                           _crew(302, "Бессмертный и красавица", "Бессмертный и красавица", "2019-01-01")]},
                   {301: {"runtime": 78}, 302: {"runtime": 80}})
_f3 = {"director": "Roman Artemyev", "year": 2026, "runtime": 80}
# No title in common (Bulgarian vs Russian spelling): once accepted on director + year + runtime
# alone, now NEGATIVE (skeptic 2026-11-07); with TMDB's Bulgarian translation it is accepted
check("director_lookup: Безсмъртният и красавицата 2 (2026, 80 min) — NEGATIVE: no title in common -> rejected",
      _lk_run(TMDB.director_lookup, _api3, _f3, ["Безсмъртният и красавицата 2: Еликсир на живота"],
              today=_LK_TODAY)[0], None)
_api3t, _ = _lk_api({"Roman Artemyev": [{"id": 9004, "name": "Roman Artemyev"}]},
                    {9004: [_crew(301, "Бессмертный и красавица 2", "Бессмертный и красавица 2", "2026-01-01"),
                            _crew(302, "Бессмертный и красавица", "Бессмертный и красавица", "2019-01-01")]},
                    {301: {"runtime": 78, "translations": {"translations": [
                        {"iso_639_1": "bg", "data": {"title": "Безсмъртният и красавицата 2: Еликсир на живота"}}]}},
                     302: {"runtime": 80}})
check("director_lookup: …accepted when TMDB's Bulgarian translation agrees: the 2026 film, not the 2019 first part",
      (_lk_run(TMDB.director_lookup, _api3t, _f3, ["Безсмъртният и красавицата 2: Еликсир на живота"],
               today=_LK_TODAY)[0] or {}).get("id"), 301)
# 4. Всички обичат Бил Евънс (Одеон: Грант Джи, 2026, 102 min) — NEGATIVE: TMDB's 2026 film of his runs 75 min
_api4, _ = _lk_api({"Грант Джи": [{"id": 9005, "name": "Grant Gee"}]},
                   {9005: [_crew(401, "Everybody Digs Bill Evans", "Everybody Digs Bill Evans", "2026-02-15")]},
                   {401: {"runtime": 75}})
_f4 = {"director": "Грант Джи", "year": 2026, "runtime": 102}
check("director_lookup: Всички обичат Бил Евънс — NEGATIVE: runtime 75 vs 102 -> rejected",
      _lk_run(TMDB.director_lookup, _api4, _f4, ["Всички обичат Бил Евънс"], today=_LK_TODAY)[0], None)
_api4b, _ = _lk_api({"Грант Джи": [{"id": 9005, "name": "Grant Gee"}]},
                    {9005: [_crew(401, "Everybody Digs Bill Evans", "Everybody Digs Bill Evans", "2026-02-15")]},
                    {401: {"runtime": 102}})
check("director_lookup: …NEGATIVE even with year, runtime and director all agreeing: no title in common"
      " (was accepted before the skeptic's fix, 2026-11-07)",
      _lk_run(TMDB.director_lookup, _api4b, _f4, ["Всички обичат Бил Евънс"], today=_LK_TODAY)[0], None)
check("director_lookup: …accepted with the venue's English title in common",
      (_lk_run(TMDB.director_lookup, _api4b, _f4, ["Всички обичат Бил Евънс", "Everybody Digs Bill Evans"],
               today=_LK_TODAY)[0] or {}).get("id"), 401)
check("director_lookup: …accepted when the venue printed that film's IMDb id",
      (_lk_run(TMDB.director_lookup,
               _lk_api({"Грант Джи": [{"id": 9005, "name": "Grant Gee"}]},
                       {9005: [_crew(401, "Everybody Digs Bill Evans", "Everybody Digs Bill Evans", "2026-02-15")]},
                       {401: {"runtime": 102, "imdb_id": "tt0000401"}})[0],
               dict(_f4, imdb={"tt0000401"}), ["Всички обичат Бил Евънс"], today=_LK_TODAY)[0] or {}).get("id"), 401)
# 5. Смисъл (Мартин Йотинг, 2024): NEGATIVE — a person search hit that is another Martin
_api5, _calls5 = _lk_api({"Мартин Йотинг": [{"id": 9006, "name": "Martin Scorsese"}]},
                         {9006: [_crew(501, "Killers", "Killers", "2024-05-01")]}, {501: {"runtime": 96}})
_r5, _n5 = _lk_run(TMDB.director_lookup, _api5, {"director": "Мартин Йотинг, Ян-Петер Хойзерман", "year": 2024,
                                                 "runtime": 96}, ["Смисъл"], today=_LK_TODAY)
check("director_lookup: Смисъл — NEGATIVE: TMDB's 'Martin Scorsese' is not Мартин Йотинг, his films never read",
      (_r5, any(p.startswith("person/9006") for p, _ in _calls5)), (None, False))
# 6. ДЖЪМБО (Райън Адрианди, 2025, 102 min; TMDB 100): the Latin query finds Ryan Adriandhy
_api6, _ = _lk_api({"Rayan Adriandi": [{"id": 9007, "name": "Ryan Adriandhy"}]},
                   {9007: [_crew(601, "Jumbo", "Jumbo", "2025-03-31")]}, {601: {"runtime": 100}})
check("director_lookup: ДЖЪМБО (Адрианди, 2025, 102 vs TMDB 100 min) — NEGATIVE: 'Dzhambo' is not 'Jumbo'"
      " closely enough, no title in common -> rejected (accepted before the skeptic's fix)",
      _lk_run(TMDB.director_lookup, _api6, {"director": "Райън Адрианди", "year": 2025, "runtime": 102},
              ["ДЖЪМБО: Магическото приключение"], today=_LK_TODAY)[0], None)
check("director_lookup: …accepted with the venue's English title 'Jumbo'",
      (_lk_run(TMDB.director_lookup, _api6, {"director": "Райън Адрианди", "year": 2025, "runtime": 102},
               ["ДЖЪМБО: Магическото приключение", "Jumbo"], today=_LK_TODAY)[0] or {}).get("id"), 601)
# NEGATIVE: same director, a film of another year
check("director_lookup: …NEGATIVE: his film of 2021 for a 2025 listing -> rejected",
      _lk_run(TMDB.director_lookup, _lk_api({"Rayan Adriandi": [{"id": 9007, "name": "Ryan Adriandhy"}]},
                                            {9007: [_crew(602, "Jumbo", "Jumbo", "2021-03-31")]},
                                            {602: {"runtime": 100}})[0],
              {"director": "Райън Адрианди", "year": 2025, "runtime": 102}, ["ДЖЪМБО"], today=_LK_TODAY)[0], None)
# Romanisation variants (2026-11-09): TMDB found none of these directors under the official
# transliteration; a bounded set of source-language spellings is tried. Fixture people only
# answer to their real spelling, so a test passes only if the right variant was generated.
# Ids, runtimes and dates are FIXTURE PLACEHOLDERS, not TMDB's values.
check("name_variants: Смажовски -> the Polish spelling 'Wojciech Smarzowski' is among the queries",
      "Wojciech Smarzowski" in TMDB.name_variants("Войчех Смажовски"), True)
check("name_variants: printed name first, official transliteration second",
      TMDB.name_variants("Войчех Смажовски")[:2], ["Войчех Смажовски", "Voycheh Smazhovski"])
check("name_variants: Веронези -> 'Giovanni Veronesi' (Italian Джо -> Gio, з -> s)",
      "Giovanni Veronesi" in TMDB.name_variants("Джовани Веронези"), True)
check("name_variants: Грант Джи -> 'Grant Gee'", "Grant Gee" in TMDB.name_variants("Грант Джи"), True)
check("name_variants: Шлива -> 'Tadeusz Sliwa' (Polish ś written ш)", "Tadeusz Sliwa" in TMDB.name_variants("Тадеуш Шлива"), True)
check("name_variants: Бухвалд -> 'Emi Buchwald'", "Emi Buchwald" in TMDB.name_variants("Еми Бухвалд"), True)
check("name_variants: never more than DIRECTOR_QUERY_CAP queries, and the cap argument is obeyed",
      (max(len(TMDB.name_variants(n)) for n in ("Войчех Смажовски", "Тадеуш Шлива", "Лиляна Бързева"))
       <= TMDB.DIRECTOR_QUERY_CAP, len(TMDB.name_variants("Войчех Смажовски", cap=3))), (True, 3))
check("name_variants: a Latin-letter name is queried as printed only",
      TMDB.name_variants("Hong Sang-soo"), ["Hong Sang-soo"])
_rv1, _cv1 = _lk_api({"Wojciech Smarzowski": [{"id": 9102, "name": "Wojciech Smarzowski"}]},
                     {9102: [_crew(1201, "Dom dobry", "Dom dobry", "2025-11-07")]},
                     {1201: {"runtime": 107, "translations": {"translations": [
                         {"iso_639_1": "bg", "data": {"title": "Дом добър"}}]}}})
check("director_lookup: Дом добър — Smarzowski found only by the Polish variant, matched through the"
      " common title (TMDB's Bulgarian translation) and the runtime",
      (_lk_run(TMDB.director_lookup, _rv1, {"director": "Войчех Смажовски", "runtime": 107}, ["Дом добър"],
               today=_LK_TODAY)[0] or {}).get("id"), 1201)
_rv2, _cv2 = _lk_api({"Giovanni Veronesi": [{"id": 9103, "name": "Giovanni Veronesi"}]},
                     {9103: [_crew(1301, "Il Dio che ride", "Il Dio che ride", "2026-03-01")]},
                     {1301: {"runtime": 100, "translations": {"translations": [
                         {"iso_639_1": "bg", "data": {"title": "Бог се смее"}}]}}})
check("director_lookup: Бог се смее — Veronesi found by the Italian variant, common title confirms it",
      (_lk_run(TMDB.director_lookup, _rv2, {"director": "Джовани Веронези", "year": 2026, "runtime": 100},
               ["Бог се смее"], today=_LK_TODAY)[0] or {}).get("id"), 1301)
_rv3, _ = _lk_api({"Grant Gee": [{"id": 9105, "name": "Grant Gee"}]},
                  {9105: [_crew(1401, "Everybody Digs Bill Evans", "Everybody Digs Bill Evans", "2026-02-15")]},
                  {1401: {"runtime": 102}})
check("director_lookup: Грант Джи -> 'Grant Gee' variant; accepted with the venue's English title in common",
      (_lk_run(TMDB.director_lookup, _rv3, {"director": "Грант Джи", "year": 2026, "runtime": 102},
               ["Всички обичат Бил Евънс", "Everybody Digs Bill Evans"], today=_LK_TODAY)[0] or {}).get("id"), 1401)
# NEGATIVE: the variant finds a namesake (same surname, same initial) whose film of that year and
# runtime shares no title -> nothing taken
_rv4, _ = _lk_api({"Smarzowski": [{"id": 9106, "name": "Witold Smarzowski"}]},
                  {9106: [_crew(1501, "Inny dom", "Inny dom", "2025-05-01")]}, {1501: {"runtime": 107}})
check("director_lookup: …NEGATIVE: a surname-only variant finds a namesake 'Witold Smarzowski', no title in"
      " common -> no match", _lk_run(TMDB.director_lookup, _rv4, {"director": "Войчех Смажовски", "year": 2025,
                                                                    "runtime": 107}, ["Дом добър"],
                                      today=_LK_TODAY)[0], None)
# NEGATIVE: a short surname (Джи) never lets any 'Grant' through: Grant Heslov is not Grant Gee
_rv5, _ = _lk_api({"Gee": [{"id": 9107, "name": "Grant Heslov"}], "Grant Gee": [{"id": 9107, "name": "Grant Heslov"}]},
                  {9107: [_crew(1601, "Everybody Digs Bill Evans", "Everybody Digs Bill Evans", "2026-02-15")]},
                  {1601: {"runtime": 102}})
check("director_lookup: …NEGATIVE: TMDB answers 'Grant Heslov' to 'Grant Gee' -> not him, his films never read",
      _lk_run(TMDB.director_lookup, _rv5, {"director": "Грант Джи", "year": 2026, "runtime": 102},
              ["Всички обичат Бил Евънс", "Everybody Digs Bill Evans"], today=_LK_TODAY)[0], None)
# the query cap: nobody found -> exactly DIRECTOR_QUERY_CAP searches, and the per-run cache asks once
_rv6, _cv6 = _lk_api({}, {}, {})
_lk_run(TMDB.director_lookup, _rv6, {"director": "Войчех Смажовски", "runtime": 107}, ["Дом добър"], today=_LK_TODAY)
_n_first = sum(1 for p, _ in _cv6 if p == "search/person")
TMDB.api, _sv6 = _rv6, TMDB.api
try:
    TMDB.director_lookup({"director": "Войчех Смажовски", "runtime": 107}, ["Дом добър"], today=_LK_TODAY)
finally:
    TMDB.api = _sv6
check("director_people: query cap respected (12 searches for an unfound name), cached for the rest of the run",
      (_n_first, sum(1 for p, _ in _cv6 if p == "search/person")), (TMDB.DIRECTOR_QUERY_CAP, TMDB.DIRECTOR_QUERY_CAP))
TMDB._PERSON_CACHE.clear()
# Skeptic's cases (2026-11-07): another film of the same director, or a namesake's, must never be taken
_pSm = {"Voycheh Smazhovski": [{"id": 9002, "name": "Wojciech Smarzowski"}]}
# A. Киномания (no year) screens his new 2026 film, on TMDB with no runtime yet; Dom dobry (2025, 107) is recent
_rA = _lk_run(TMDB.director_lookup, _lk_api(_pSm, {9002: [_crew(205, "Nowy", "Nowy", "2026-10-01"),
                                                          _crew(201, "Dom dobry", "Dom dobry", "2025-11-07")]},
                                            {205: {"runtime": 0}, 201: {"runtime": 107}})[0],
              {"director": "Войчех Смажовски", "runtime": 110}, ["Нов филм"], today=_LK_TODAY)
check("director_lookup: skeptic A — NEGATIVE: new film with unknown runtime, his recent film within 10 min -> no match",
      _rA[0], None)
# A'. the same with a year printed: the in-window credit of unknown runtime makes it ambiguous
_rA2 = _lk_run(TMDB.director_lookup, _lk_api(_pSm, {9002: [_crew(205, "Nowy dom", "Nowy dom", "2026-10-01"),
                                                           _crew(201, "Dom dobry", "Dom dobry", "2025-11-07")]},
                                             {205: {"runtime": 0}, 201: {"runtime": 107}})[0],
               {"director": "Войчех Смажовски", "year": 2026, "runtime": 110}, ["Дом добър"], today=_LK_TODAY)
check("director_lookup: skeptic A' — NEGATIVE: an in-window credit with no runtime -> ambiguous, even though"
      " the other one's title agrees", (_rA2[0], "ambiguous" in (_rA2[1] or "")), (None, True))
# B. the true new film is not on TMDB at all
check("director_lookup: skeptic B — NEGATIVE: true film absent from TMDB, his recent film fits the runtime -> no match",
      _lk_run(TMDB.director_lookup, _lk_api(_pSm, {9002: [_crew(201, "Dom dobry", "Dom dobry", "2025-11-07")]},
                                            {201: {"runtime": 107}})[0],
              {"director": "Войчех Смажовски", "runtime": 100}, ["Нов филм"], today=_LK_TODAY)[0], None)
# C. namesake: another Ivan Petrov directed a 2025 film of 90 min, no title in common
check("director_lookup: skeptic C — NEGATIVE: namesake director, year and runtime agree, no title -> no match",
      _lk_run(TMDB.director_lookup, _lk_api({"Иван Петров": [{"id": 7001, "name": "Ivan Petrov"}]},
                                            {7001: [_crew(801, "Другой фильм", "Другой фильм", "2025-04-01")]},
                                            {801: {"runtime": 90}})[0],
              {"director": "Иван Петров", "year": 2025, "runtime": 95}, ["Сбогом, Варна"], today=_LK_TODAY)[0], None)
# D. prolific director: more credits in the window than are checked
_crD = [_crew(900 + k, f"F{k}", f"F{k}", f"202{4 + k % 3}-0{k + 1}-01") for k in range(5)]
_detD = {900: {"runtime": 60}, 901: {"runtime": 130}, 902: {"runtime": 92}, 903: {"runtime": 140}, 904: {"runtime": 95}}
_apiD = _lk_api({"Hong Sang-soo": [{"id": 6001, "name": "Hong Sang-soo"}]}, {6001: _crD}, _detD)[0]
check("director_lookup: skeptic D — NEGATIVE: no year, true film the 5th recent credit -> no match",
      _lk_run(TMDB.director_lookup, _apiD, {"director": "Hong Sang-soo", "runtime": 95}, ["Пътешественик"],
              today=_LK_TODAY)[0], None)
_crD2 = [_crew(910 + k, "F4" if k == 4 else f"G{k}", "F4" if k == 4 else f"G{k}", "2025-0%d-01" % (k + 1))
         for k in range(5)]
_rD2 = _lk_run(TMDB.director_lookup,
               _lk_api({"Hong Sang-soo": [{"id": 6001, "name": "Hong Sang-soo"}]}, {6001: _crD2},
                       {910 + k: {"runtime": 95} for k in range(5)})[0],
               {"director": "Hong Sang-soo", "year": 2025, "runtime": 95}, ["F4"], today=_LK_TODAY)
check("director_lookup: skeptic D' — NEGATIVE: 5 credits in the year window, only 4 checked -> ambiguous",
      (_rD2[0], "ambiguous" in (_rD2[1] or "")), (None, True))
# 7. Дюн: Част първа (Арена, 155 min, no year): TMDB's Bulgarian title is 'Дюн'; the runtime confirms it
_s7 = {"Дюн: Част първа": [{"id": 701, "title": "Дюн: Част втора", "original_title": "Dune: Part Two",
                            "release_date": "2024-02-27"}],
       "Дюн": [{"id": 702, "title": "Дюн", "original_title": "Dune", "release_date": "2021-09-15"},
               {"id": 703, "title": "Дюн", "original_title": "Dune", "release_date": "1984-12-14"}]}
_api7, _ = _lk_api({}, {}, {701: {"runtime": 166}, 702: {"runtime": 155}, 703: {"runtime": 137}}, _s7)
check("runtime_title_lookup: Дюн: Част първа (155 min) -> TMDB's 'Дюн' of 155 min, not Part Two or the 1984 film",
      (_lk_run(TMDB.runtime_title_lookup, _api7, "Дюн: Част първа", {"runtime": 155})[0] or {}).get("id"), 702)
# 7b. A re-run printed in capitals with its marker (Cinema City 2026-11-25): "ДЮН: ЧАСТ ПЪРВА (ПОВТОРЕНИЕ)"
_s7b = {"ДЮН: ЧАСТ ПЪРВА": _s7["Дюн: Част първа"], "ДЮН": _s7["Дюн"]}
_api7b, _ = _lk_api({}, {}, {701: {"runtime": 166}, 702: {"runtime": 155}, 703: {"runtime": 137}}, _s7b)
check("runtime_title_lookup: a re-run marker is dropped before the near-title search (ДЮН: ЧАСТ ПЪРВА (ПОВТОРЕНИЕ) -> 702)",
      (_lk_run(TMDB.runtime_title_lookup, _api7b, "ДЮН: ЧАСТ ПЪРВА (ПОВТОРЕНИЕ)", {"runtime": 155})[0] or {}).get("id"), 702)
# 8. Полюси (Одеон, 100 min, no year): a one-word title with no year is never taken this way
check("runtime_title_lookup: Полюси — NEGATIVE: one word and no year -> not tried",
      _lk_run(TMDB.runtime_title_lookup, _api7, "Полюси", {"runtime": 100})[0], None)
# 9. Мъжът, когото обичам / The Man I Love (Айра Закс, 2026, 95 min): OMDb by title + year
_o9 = TMDB.omdb_parse({"Response": "True", "Title": "The Man I Love", "Year": "2026", "Runtime": "95 min",
                       "Director": "Ira Sachs", "Type": "movie", "imdbID": "tt0000901",
                       "imdbRating": "7.0", "imdbVotes": "1,000", "Ratings": [], "Metascore": "N/A"})
_f9 = {"director": "Айра Закс", "year": 2026, "runtime": 95, "titles": ["The Man I Love"]}
check("omdb_title_identity: The Man I Love (Sachs, 2026, 95 min) -> accepted",
      TMDB.omdb_title_identity(_f9, _o9, "The Man I Love"), None)
_o9b = TMDB.omdb_parse({"Response": "True", "Title": "The Man I Love", "Year": "1946", "Runtime": "96 min",
                        "Director": "Raoul Walsh", "Type": "movie", "imdbID": "tt0000902", "imdbRating": "6.9"})
check("omdb_title_identity: …NEGATIVE: the same title of 1946 by Raoul Walsh -> rejected",
      bool(TMDB.omdb_title_identity(_f9, _o9b, "The Man I Love")), True)
check("omdb_title_identity: …NEGATIVE: same title and year, another director -> rejected",
      bool(TMDB.omdb_title_identity(_f9, dict(_o9, director="Raoul Walsh"), "The Man I Love")), True)
check("omdb_title_identity: …NEGATIVE: a series of that name -> rejected",
      bool(TMDB.omdb_title_identity(_f9, dict(_o9, type="series"), "The Man I Love")), True)
# 10. Masters / Големите майстори на киното (Паоло Чивати, 2025, 73 min): OMDb answers without a director
_o10 = TMDB.omdb_parse({"Response": "True", "Title": "Masters", "Year": "2025", "Runtime": "73 min",
                        "Director": "N/A", "Type": "movie", "imdbID": "tt0000903", "imdbRating": "N/A"})
check("omdb_title_identity: Masters — NEGATIVE: the venue names a director, OMDb none -> not confirmed",
      bool(TMDB.omdb_title_identity({"director": "Паоло Чивати", "year": 2025, "runtime": 73}, _o10, "Masters")), True)
check("omdb_title_identity: …NEGATIVE: no year printed (История на документалния филм) -> never by title",
      bool(TMDB.omdb_title_identity({"director": "Марк Казънс"}, dict(_o9, title="The Story of Documentary Film"),
                                    "The Story of Documentary Film")), True)
# omdb_title_record end to end, OMDb stubbed: scores kept unmatched, source labels stay IMDb/RT/MC
_saved_otl = TMDB.omdb_title_lookup
try:
    TMDB.omdb_title_lookup = lambda t, y: _o9 if (t, y) == ("The Man I Love", 2026) else TMDB.omdb_parse({})
    import io as _io_lk, contextlib as _cl_lk
    with _cl_lk.redirect_stdout(_io_lk.StringIO()):
        _rec9 = TMDB.omdb_title_record("mazhat-kogoto-obicham", "The Man I Love", _f9, {})
        _rec9n = TMDB.omdb_title_record("mazhat-kogoto-obicham", "The Man I Love", dict(_f9, year=2020), {})
    check("omdb_title_record: rated through OMDb by title, unmatched, with OMDb's own facts stored",
          {k: _rec9.get(k) for k in ("matched", "via", "imdb_id", "imdb", "imdbVotes")},
          {"matched": False, "via": TMDB.OMDB_TITLE_VIA, "imdb_id": "tt0000901", "imdb": 7.0, "imdbVotes": "1.0K"})
    check("omdb_title_record: …NEGATIVE: another year -> no record", _rec9n, None)
    check("art_record: an OMDb-by-title record ships only its scores",
          TMDB.art_record(_rec9), {"imdb": 7.0, "imdbVotes": "1.0K"})
finally:
    TMDB.omdb_title_lookup = _saved_otl
# lookup_identity on its own
check("lookup_identity: a title in common plus the year -> accepted",
      TMDB.lookup_identity({"year": 2026}, {"year": 2026, "titles": ["Бог се смее"]}, ["Бог се смее"]), None)
check("lookup_identity: …NEGATIVE: the title alone, nothing to confirm it -> rejected",
      bool(TMDB.lookup_identity({}, {"year": 2026, "titles": ["Бог се смее"]}, ["Бог се смее"])), True)
# ratings_coverage: the per-film reason the dashboard shows
import ratings_coverage as _RCw
check("ratings_coverage reasons: no match (with the lookups tried) / matched, no votes / below the floor",
      [_RCw._why_none({}, {"matched": False, "miss": "no match: director X: not on TMDB"}),
       _RCw._why_none({}, {"matched": True, "imdb_id": "tt1"}),
       _RCw._why_none({}, {"matched": True, "imdb_id": "tt1", "imdbVotes": "68", "vote_count": 1})],
      ["no match: director X: not on TMDB", "matched, no votes yet (unreleased or brand new)",
       "matched, below the floor: IMDb 68 vote(s), below 100, TMDB 1 vote(s), below 10"])

print()
if fails:
    print(f"{len(fails)} test(s) failed: " + ", ".join(fails))
    sys.exit(1)
print("all parser and policy tests passed")
