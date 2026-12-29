#!/usr/bin/env python3
"""Gate-level tests for verify_build.py (CODE-04, CODE-02, CODE-12, F3 festival rows).

Each test builds a minimal HTML page in /tmp and runs verify_build.py on it,
checking whether it exits 0 (pass) or non-zero (fail).  No network, ~2 seconds.

    python3 scripts/test_verify.py

Exit 0 = gate behaves correctly on all four probes.
"""
import os, sys, pathlib, subprocess, textwrap, tempfile, datetime

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERIFY = str(ROOT / "scripts" / "verify_build.py")
PYTHON = sys.executable

fails: list[str] = []


def check(name: str, passed: bool) -> None:
    if passed:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}")
        fails.append(name)


# ---------------------------------------------------------------------------
# Helpers for minimal HTML skeleton
# ---------------------------------------------------------------------------

_FUTURE = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
_NOW_ISO = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
# The fixtures' listing window ends well after their furthest date (today + 30 days):
# a fixed "2026-12-31" left the 5c2 coverage fixtures' last shows outside it from
# 2026-12-04 on (108/108 counted instead of 120/120).
_WINDOW_TO = (datetime.date.today() + datetime.timedelta(days=120)).isoformat()

# Floor values from verify_build.py:
# FILMS>=20, SHOWTIMES>=80, CINEMAS>=8, SHOWS>=20, PERFORMANCES>=40, THEATRES>=6
import json as _json

def _bulk_films(n=20):
    return _json.dumps([{"id": f"f{i}", "bg": f"Филм {i}", "en": f"Film {i}",
                         "year": 2026, "country": "BG", "duration": 90, "genres": []}
                        for i in range(n)])

def _bulk_cinemas(n=8):
    return _json.dumps([{"id": f"cinema{i}", "chain": "CC", "name": f"Cinema {i}", "city": "Sofia"}
                        for i in range(n)])

def _bulk_booking(n=8):
    """BOOKING for all cinemas so the gate does not complain about missing ticket links."""
    return _json.dumps({f"cinema{i}": {"label": f"CC{i}", "url": f"https://example{i}.bg/"}
                        for i in range(n)})

def _bulk_showtimes(n=80):
    # Use cinema0..cinema7 with f0..f19, future date
    rows = []
    for i in range(n):
        rows.append([f"f{i % 20}", f"cinema{i % 8}", _FUTURE, ["10:00"]])
    return _json.dumps(rows)

_OPERA_VENUE = {"id": "opera", "name": "Софийска опера и балет", "nameEn": "Sofia Opera and Ballet", "kind": "opera"}


def _bulk_theatres(n=6, opera=1):
    """n plain theatres, then `opera` venues with kind "opera" (the gate wants exactly one)."""
    return _json.dumps([{"id": f"th{i}", "name": f"Театър {i}", "nameEn": f"Theatre {i}"} for i in range(n)]
                       + [dict(_OPERA_VENUE, id="opera" if k == 0 else f"opera{k}") for k in range(opera)],
                       ensure_ascii=False)

def _bulk_shows(n=20):
    return _json.dumps([{"id": f"show{i}", "title": f"Спектакъл {i}",
                         "titleEn": f"Show {i}", "theatre": f"th{i % 6}"}
                        for i in range(n)])

def _bulk_performances(n=40, date_offset=0):
    """Generate n unique performances (different show+date+time combos)."""
    rows = []
    base = datetime.date.today() + datetime.timedelta(days=1 + date_offset)
    for i in range(n):
        # Each row gets a unique date (day base+i//4) and a unique time slot
        d = (base + datetime.timedelta(days=i // 4)).isoformat()
        times = ["10:00", "14:00", "18:00", "20:00"]
        rows.append([f"show{i % 20}", d, times[i % 4], "Основна сцена", ""])
    return _json.dumps(rows)


# the gate compares the page with site_config, so the tests use the same value
from site_config import SITE_URL as _SITE_URL_FOR_TEST

def _minimal_html(snapshot_extra: str = "", extra_js: str = "",
                  showtimes_override: str = "",
                  performances_override: str = "",
                  vlinks_override: str = "",
                  site_url: str = "") -> str:
    """Build a valid-enough page for the gate, meeting all floor requirements.

    All three SHOWTIMES/PERFORMANCES/VLINKS can be overridden for special test cases.
    The <head> includes the OG / Twitter Card meta tags required by check 6a.
    site_url defaults to _SITE_URL_FOR_TEST; pass a different value to test the
    SITE_URL consistency check (6a2), or "" to omit the SITE_URL declaration.
    """
    # Build floor-meeting defaults
    films_js      = _bulk_films()
    cinemas_js    = _bulk_cinemas()
    theatres_js   = _bulk_theatres()
    shows_js      = _bulk_shows()

    # When overriding we must not also re-generate bulk rows that create cross-ref errors
    if showtimes_override:
        st_data = showtimes_override
    else:
        st_data = _bulk_showtimes()

    if performances_override:
        pf_data = performances_override
    else:
        pf_data = _bulk_performances()

    vlinks_data = vlinks_override if vlinks_override else "[]"

    # SYN_EN / TITLE_EN must cover every film id
    film_ids = [f"f{i}" for i in range(20)]
    syn_en_js   = _json.dumps({fid: "Synopsis." for fid in film_ids})
    title_en_js = _json.dumps({fid: f"Film {fid}" for fid in film_ids})

    snap_gen = f',"generated":"{_NOW_ISO}"' + snapshot_extra
    _og_image = f"{_SITE_URL_FOR_TEST}/share/share-preview.jpg"
    _site_url_line = (f'const SITE_URL="{site_url or _SITE_URL_FOR_TEST}";'
                      if site_url != "OMIT" else "")
    return textwrap.dedent(f"""\
        <!doctype html><html><head><meta charset="utf-8"/>
        <meta property="og:type" content="website"/>
        <meta property="og:site_name" content="Sofia Gleda"/>
        <meta property="og:url" content="{_SITE_URL_FOR_TEST}/"/>
        <meta property="og:title" content="София гледа"/>
        <meta property="og:description" content="Афишът на кината и театрите в София."/>
        <meta property="og:image" content="{_og_image}"/>
        <meta property="og:locale" content="bg_BG"/>
        <meta name="twitter:card" content="summary_large_image"/>
        <meta name="twitter:title" content="София гледа"/>
        <meta name="twitter:image" content="{_og_image}"/>
        </head><body>
        <script>/* SOFIA-DATA-START */
        const SNAPSHOT={{"window":{{"from":"2026-09-15","to":"{_WINDOW_TO}"}}{snap_gen}}};
        const CINEMAS={cinemas_js};
        const FILMS={films_js};
        const SHOWTIMES={st_data};
        const THEATRES={theatres_js};
        const SHOWS={shows_js};
        const PERFORMANCES={pf_data};
        const EVENTS=[];
        const BOOKING={_bulk_booking()};
        const TICKET_HUBS=[];
        const FILM_EXTRA={{}};
        const SHOW_EXTRA={{}};
        const TASTE_FILMS=[];
        const TASTE_SHOWS=[];
        const VENUE_UNTIL={{}};
        const LINKS=[];
        const VLINKS={vlinks_data};
        const PRELIM_FROM={{}};
        {_site_url_line}
        {extra_js}
        /* SOFIA-DATA-END */</script>
        <script>/* SOFIA-POSTERS-START */
        const POSTERS={{}};
        const SHOWART={{}};
        const SYN_EN={syn_en_js};
        const TITLE_EN={title_en_js};
        const FILMINFO={{}};
        /* SOFIA-POSTERS-END */</script>
        </body></html>
    """)


sys.path.insert(0, str(ROOT / "scripts"))
import csp as _csp  # noqa: E402


def _finish(html: str) -> str:
    """What build_index.py and csp.py give every real page: the referrer policy meta
    and the Content-Security-Policy meta for its scripts (the gate requires both).
    Pages for the other checks get them here; the CSP tests below pass finish=False."""
    if 'name="referrer"' not in html:
        html = html.replace("<head>", '<head><meta name="referrer" content="strict-origin-when-cross-origin">', 1)
    try:
        return _csp.stamp(html, strict=False)
    except _csp.CSPError:
        return html


def _run(html_content: str, skip_smoke: bool = True,
         skip_freshness: bool = False,
         extra_env: dict | None = None, finish: bool = True) -> int:
    """Write HTML to a tmp file, run verify_build.py, return exit code.

    verify_build.py reads the HTML path from SOFIA_HTML env var (not argv).
    """
    if finish:
        html_content = _finish(html_content)
    env = dict(os.environ)
    env["SOFIA_SKIP_SMOKE"] = "1" if skip_smoke else "0"
    env["SOFIA_GA_MEASUREMENT_ID"] = ""      # analytics off unless a test sets an ID
    if skip_freshness:
        env["SOFIA_SKIP_FRESHNESS"] = "1"
    else:
        # An inherited flag (CI sets it for the publish gate) must not bypass the
        # freshness checks this suite expects to fail.
        env.pop("SOFIA_SKIP_FRESHNESS", None)
    if extra_env:
        env.update(extra_env)
    with tempfile.NamedTemporaryFile(suffix=".html", mode="w",
                                     encoding="utf-8", delete=False) as fh:
        fh.write(html_content)
        path = fh.name
    env["SOFIA_HTML"] = path
    try:
        result = subprocess.run(
            [PYTHON, VERIFY],
            capture_output=True, text=True, env=env
        )
        return result.returncode
    finally:
        os.unlink(path)


def _run_out(html_content: str,
             extra_env: dict | None = None, finish: bool = True) -> tuple[int, str]:
    """Like _run (smoke and freshness skipped), but also returns the gate's output,
    so a test can tell WHICH check failed."""
    if finish:
        html_content = _finish(html_content)
    env = dict(os.environ, SOFIA_SKIP_SMOKE="1", SOFIA_SKIP_FRESHNESS="1",
               SOFIA_GA_MEASUREMENT_ID="")      # analytics off unless a test sets an ID
    if extra_env:
        env.update(extra_env)
    with tempfile.NamedTemporaryFile(suffix=".html", mode="w",
                                     encoding="utf-8", delete=False) as fh:
        fh.write(html_content)
        path = fh.name
    env["SOFIA_HTML"] = path
    try:
        result = subprocess.run([PYTHON, VERIFY], capture_output=True, text=True, env=env)
        return result.returncode, result.stdout + result.stderr
    finally:
        os.unlink(path)


# ---------------------------------------------------------------------------
# Test 1: a good build passes (baseline)
# ---------------------------------------------------------------------------
print("CODE-04 / baseline: a good build passes")
check("good build exits 0",
      _run(_minimal_html(), skip_freshness=True) == 0)


# ---------------------------------------------------------------------------
# Test 2 (CODE-04): a page with a JS syntax error must FAIL the gate
# ---------------------------------------------------------------------------
print("\nCODE-04: broken JS must fail")
# Inject a syntax error into the page (const node parens mismatch)
broken_js = "const _SYNTAX_ERROR = function({unclosed{;"
check("broken-JS page exits non-zero",
      _run(_minimal_html(extra_js=broken_js), skip_freshness=True) != 0)

# ---------------------------------------------------------------------------
# Test 3 (CODE-02): missing SNAPSHOT.generated must FAIL
# ---------------------------------------------------------------------------
print("\nCODE-02: freshness gate")

# Replace the generated field with nothing by using snapshot_extra trick:
# _minimal_html() inserts `,"generated":"<NOW>"` + snapshot_extra in SNAPSHOT.
# To drop generated we build the page and then strip the generated field.
_good_html = _minimal_html()
no_gen_html = _good_html.replace(f',"generated":"{_NOW_ISO}"', "")
check("missing generated field exits non-zero",
      _run(no_gen_html, skip_freshness=False) != 0)

# Stale build: generated = 48 hours ago
stale_ts = (datetime.datetime.now(datetime.timezone.utc)
            - datetime.timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
stale_html = _good_html.replace(f'"generated":"{_NOW_ISO}"', f'"generated":"{stale_ts}"')
check("stale generated (48h ago) exits non-zero",
      _run(stale_html, skip_freshness=False) != 0)

# An inherited SOFIA_SKIP_FRESHNESS=1 (CI sets it for the publish gate) must not
# leak into the checks above: they still expect the stale build to fail.
_prev_skip = os.environ.get("SOFIA_SKIP_FRESHNESS")
os.environ["SOFIA_SKIP_FRESHNESS"] = "1"
try:
    check("inherited SOFIA_SKIP_FRESHNESS=1 does not bypass skip_freshness=False",
          _run(stale_html, skip_freshness=False) != 0)
finally:
    if _prev_skip is None:
        os.environ.pop("SOFIA_SKIP_FRESHNESS", None)
    else:
        os.environ["SOFIA_SKIP_FRESHNESS"] = _prev_skip

# SOFIA_SKIP_FRESHNESS=1 must bypass freshness failure
check("SOFIA_SKIP_FRESHNESS=1 bypasses stale-freshness failure",
      _run(stale_html, skip_freshness=True) == 0)

# No upcoming rows: all SHOWTIMES and PERFORMANCES in the past
_PAST = (datetime.date.today() - datetime.timedelta(days=5)).isoformat()
# Override SHOWTIMES and PERFORMANCES with past-only data (but keep floor counts)
_past_showtimes = _json.dumps([[f"f{i % 20}", f"cinema{i % 8}", _PAST, ["10:00"]] for i in range(80)])
_past_perfs     = _json.dumps([[f"show{i % 20}", _PAST, "20:00", "Основна сцена", ""] for i in range(40)])
empty_upcoming = _minimal_html(
    showtimes_override=_past_showtimes,
    performances_override=_past_perfs,
)
check("no upcoming rows exits non-zero",
      _run(empty_upcoming, skip_freshness=False) != 0)


# ---------------------------------------------------------------------------
# Test 4 (CODE-12): non-http(s) URLs in data constants must FAIL
# ---------------------------------------------------------------------------
print("\nCODE-12: non-http(s) URL in data constants must fail")

# javascript: in LINKS
bad_links_html = _good_html.replace(
    "const LINKS=[];", 'const LINKS=[["f0","javascript:alert(1)"]];')
check("javascript: in LINKS exits non-zero",
      _run(bad_links_html, skip_freshness=True) != 0)

# ftp:// scheme in VLINKS — use cinema0 which is in VENUE_LINK_ALLOWLIST via our cc-sofia analog
# We need a venue that IS in VENUE_LINK_ALLOWLIST, e.g. cc-sofia.  Our cinemas are cinema0..7.
# cinema0 is NOT in VENUE_LINK_ALLOWLIST, so the allowlist check won't fire; only the scheme check does.
# But the BOOKING key is cinema0 too, so no deep=true issue.
bad_vlinks_js = _json.dumps([["f0", "vlaikova", "ftp://vlaikovacinema.com/ticket"]])
bad_vlinks_html = _good_html.replace("const VLINKS=[];", f"const VLINKS={bad_vlinks_js};")
check("ftp: in VLINKS exits non-zero",
      _run(bad_vlinks_html, skip_freshness=True) != 0)


# ---------------------------------------------------------------------------
# Test 5 (CODE-12): substring host trick must be caught
# ---------------------------------------------------------------------------
print("\nCODE-12: substring host bypass must fail")

# Bad URL: "notcinemacity.bg" contains "cinemacity.bg" as a substring but is
# not an exact match or a subdomain — old substring code would allow it.
trick_vlinks_js = _json.dumps([["f0", "cc-sofia", "https://notcinemacity.bg/ticket"]])
# For cc-sofia we need the VLINKS entry to be checked: use an updated CINEMAS
# that maps cinema0 -> cc-sofia id, but actually simpler to keep the VENUE_LINK_ALLOWLIST
# key "cc-sofia".  However our CINEMAS don't have id "cc-sofia". The host check still
# triggers regardless of whether the venue is registered: if the allowed list is non-empty
# (cc-sofia IS in VENUE_LINK_ALLOWLIST), the host must match exactly or as subdomain.
# Since CINEMAS uses cinema0..7 (no cc-sofia), the SHOWTIMES won't cross-ref "cc-sofia"
# so no orphan error. Only the VLINKS host check applies.
trick_vlinks_html = _good_html.replace("const VLINKS=[];", f"const VLINKS={trick_vlinks_js};")
check("substring host trick (notcinemacity.bg) exits non-zero",
      _run(trick_vlinks_html, skip_freshness=True) != 0)

# Real subdomain must PASS (sub.cinemacity.bg is fine)
subdomain_vlinks_js = _json.dumps([["f0", "cc-sofia", "https://sub.cinemacity.bg/ticket"]])
subdomain_vlinks_html = _good_html.replace("const VLINKS=[];", f"const VLINKS={subdomain_vlinks_js};")
check("legitimate subdomain (sub.cinemacity.bg) exits 0",
      _run(subdomain_vlinks_html, skip_freshness=True) == 0)

# Cine Grand: a film page must open for the row's own cinema (cinema_slug)
print("\nCine Grand film pages: the venue's own cinema_slug")
_cg_ring = "https://www.cinegrand.bg/m/veriti-imdbtt32261958?ignoreMissing=1&cinema_slug=%D1%81%D0%BE%D1%84%D0%B8%D1%8F-%D1%80%D0%B8%D0%BD%D0%B3-%D0%BC%D0%BE%D0%BB"
_cg_plain = "https://www.cinegrand.bg/m/veriti-imdbtt32261958"
check("Ring Mall film page with Ring Mall's cinema_slug exits 0",
      _run(_good_html.replace("const VLINKS=[];", "const VLINKS=" + _json.dumps([["f0", "cg-ring", _cg_ring]]) + ";"),
           skip_freshness=True) == 0)
_rc, _out = _run_out(_good_html.replace("const VLINKS=[];", "const VLINKS=" + _json.dumps([["f0", "cg-park", _cg_ring]]) + ";"))
check("Park Center row linking Ring Mall's film page exits non-zero", _rc != 0 and "other cinema" in _out)
_rc, _out = _run_out(_good_html.replace("const VLINKS=[];", "const VLINKS=" + _json.dumps([["f0", "cg-ring", _cg_plain]]) + ";"))
check("a film page without cinema_slug (older runs) is noted, not failed", _rc == 0 and "without cinema_slug" in _out)


# ---------------------------------------------------------------------------
# Test 6 (F3): festival rows — festival hosts, PRELIM_ROWS, a BOOKING per cinema
# ---------------------------------------------------------------------------
print("\nF3: festival rows")

# A festival row may link the festival's own film page / ticket shop at any
# venue, matched like CODE-12 (exact host or subdomain, never a substring)
fest_ok_js = _json.dumps([["f0", "cc-sofia", "https://www.cinelibri.com/film/x/"]])
check("festival host (www.cinelibri.com) at an allowlisted cinema exits 0",
      _run(_good_html.replace("const VLINKS=[];", f"const VLINKS={fest_ok_js};"),
           skip_freshness=True) == 0)
fest_trick_js = _json.dumps([["f0", "cc-sofia", "https://notcinelibri.com/film/x/"]])
_rc, _out = _run_out(_good_html.replace("const VLINKS=[];", f"const VLINKS={fest_trick_js};"))
check("look-alike festival host (notcinelibri.com) exits non-zero",
      _rc != 0 and "notcinelibri.com" in _out)

# PRELIM_ROWS: [[filmId, venueId, "YYYY-MM-DD"]], each a real SHOWTIMES row at a
# listed cinema (f0 plays cinema0 on _FUTURE; f1 never plays cinema0)
check("PRELIM_ROWS naming a real SHOWTIMES row exits 0",
      _run(_minimal_html(extra_js=f'const PRELIM_ROWS=[["f0","cinema0","{_FUTURE}"]];'),
           skip_freshness=True) == 0)
_rc, _out = _run_out(_minimal_html(extra_js=f'const PRELIM_ROWS=[["f1","cinema0","{_FUTURE}"]];'))
check("PRELIM_ROWS row with no SHOWTIMES row exits non-zero",
      _rc != 0 and "have no SHOWTIMES row" in _out)
_rc, _out = _run_out(_minimal_html(extra_js=f'const PRELIM_ROWS=[["f0","nowhere","{_FUTURE}"]];'))
check("PRELIM_ROWS naming a venue the app does not list exits non-zero",
      _rc != 0 and "PRELIM_ROWS names venues the app does not list" in _out)
_rc, _out = _run_out(_minimal_html(extra_js='const PRELIM_ROWS=[["f0","cinema0","13.10.2026"]];'))
check("malformed PRELIM_ROWS date exits non-zero",
      _rc != 0 and "PRELIM_ROWS entr(ies) are not" in _out)

# every cinema needs its BOOKING entry (url or inPerson)
_last = '"cinema7": {"label": "CC7", "url": "https://example7.bg/"}'
assert _last in _good_html
_rc, _out = _run_out(_good_html.replace(", " + _last, ""))
check("a cinema without a BOOKING entry exits non-zero",
      _rc != 0 and "cinemas without a BOOKING entry" in _out and "cinema7" in _out)

# SHOWATTR: {"filmId|venueId": {"YYYY-MM-DD HH:MM": "dub,3d"}, …}
# Valid entry for a known film/venue with a SHOWTIMES row should exit 0.
_sa_good = _json.dumps({"f0|cinema0": {f"{_FUTURE} 10:00": "dub"}})
check("SHOWATTR with a valid entry exits 0",
      _run(_minimal_html(extra_js=f"const SHOWATTR={_sa_good};"),
           skip_freshness=True) == 0)
_sa_badkey = _json.dumps({"f0cinema0": {f"{_FUTURE} 10:00": "dub"}})
_rc, _out = _run_out(_minimal_html(extra_js=f"const SHOWATTR={_sa_badkey};"))
check("SHOWATTR key missing pipe separator exits non-zero",
      _rc != 0 and "SHOWATTR key" in _out)
_sa_badtok = _json.dumps({"f0|cinema0": {f"{_FUTURE} 10:00": "dubbed"}})
_rc, _out = _run_out(_minimal_html(extra_js=f"const SHOWATTR={_sa_badtok};"))
check("SHOWATTR unknown token 'dubbed' exits non-zero",
      _rc != 0 and "unknown tokens" in _out)
_sa_orphan = _json.dumps({"f0|cinema0": {f"{_FUTURE} 23:59": "dub"}})
_rc, _out = _run_out(_minimal_html(extra_js=f"const SHOWATTR={_sa_orphan};"))
check("SHOWATTR entry with no matching SHOWTIMES row exits non-zero",
      _rc != 0 and "no matching SHOWTIMES row" in _out)


# ---------------------------------------------------------------------------
# Test 7 (P2F): PRELIM_ROWS — theatre show rows accepted and rejected
# PRELIM_ROWS can now contain [showId, theatreId, "YYYY-MM-DD"] theatre rows.
# The show must exist at that theatre AND have a PERFORMANCES entry on that date.
# ---------------------------------------------------------------------------
print("\nP2F: PRELIM_ROWS — theatre show rows in the gate")

# show0 is at th0; _bulk_performances has show0 on _FUTURE at 10:00, 14:00, ...
# Build a PRELIM_ROWS entry for show0 at th0 on _FUTURE (matches a PERFORMANCES row)
_perf_show0_date = _FUTURE
check("PRELIM_ROWS with a matching show/theatre/date PERFORMANCES row exits 0",
      _run(_minimal_html(extra_js=f'const PRELIM_ROWS=[["show0","th0","{_perf_show0_date}"]];'),
           skip_freshness=True) == 0)

# show0 at th0 but on a date with NO PERFORMANCES row
_rc, _out = _run_out(_minimal_html(
    extra_js=f'const PRELIM_ROWS=[["show0","th0","2025-01-01"]];'))
check("PRELIM_ROWS theatre row with no PERFORMANCES entry exits non-zero",
      _rc != 0 and ("theatre row" in _out.lower() or "PERFORMANCES" in _out))

# show0 at th1 — wrong theatre (show0 belongs to th0, not th1)
_rc, _out = _run_out(_minimal_html(
    extra_js=f'const PRELIM_ROWS=[["show0","th1","{_perf_show0_date}"]];'))
check("PRELIM_ROWS theatre row with wrong theatre exits non-zero",
      _rc != 0 and ("theatre row" in _out.lower() or "PERFORMANCES" in _out))

# Test 7 (P2D): aggregator-domain VLINKS only allowed for preliminary-only pairs
# ---------------------------------------------------------------------------
print("\nP2D: aggregator domain VLINKS rules")

# _FUTURE is today+1 (from the top of this file). For these tests we need a
# showtime date strictly after PRELIM_FROM, so use today+2 for showtimes.
_DAY_AFTER = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
_p2d_showtimes = _json.dumps(
    [[f"f{i % 20}", f"cinema{i % 8}", _DAY_AFTER, ["10:00"]] for i in range(80)])

def _with_prelim_from(base_html, pf_dict):
    """Replace `const PRELIM_FROM={};` with the given dict in the HTML."""
    return base_html.replace("const PRELIM_FROM={};",
                             f"const PRELIM_FROM={_json.dumps(pf_dict)};")

# PRELIM_FROM[cinema0] = _FUTURE (today+1). Showtimes for cinema0 use _DAY_AFTER
# (today+2). Since today+2 >= today+1, all rows are preliminary → programata OK.
_prelim_html = _with_prelim_from(
    _minimal_html(showtimes_override=_p2d_showtimes),
    {f"cinema{i}": _FUTURE for i in range(8)},
)
prel_ok_js = _json.dumps([["f0", "cinema0", "https://www.programata.bg/film/x"]])
_rc, _out = _run_out(_prelim_html.replace("const VLINKS=[];", f"const VLINKS={prel_ok_js};"))
check("programata.bg VLINKS for preliminary-only pair exits 0", _rc == 0)

# PRELIM_FROM[cinema0] = a far-future date. Showtimes for cinema0 use _DAY_AFTER
# (today+2). Since today+2 < far_future, the row is confirmed → programata FAILS.
_far_future = (datetime.date.today() + datetime.timedelta(days=365)).isoformat()
_confirmed_html = _with_prelim_from(
    _minimal_html(showtimes_override=_p2d_showtimes),
    {"cinema0": _far_future},
)
_rc2, _out2 = _run_out(_confirmed_html.replace("const VLINKS=[];", f"const VLINKS={prel_ok_js};"))
check("programata.bg VLINKS for confirmed pair exits non-zero",
      _rc2 != 0 and ("programata" in _out2 or "confirmed" in _out2))

# theatre.art.bg URL in VLINKS for a confirmed pair must FAIL.
tart_confirmed_js = _json.dumps([["f0", "cinema0", "https://theatre.art.bg/show/123"]])
_rc3, _out3 = _run_out(_confirmed_html.replace("const VLINKS=[];", f"const VLINKS={tart_confirmed_js};"))
check("theatre.art.bg VLINKS for confirmed pair exits non-zero",
      _rc3 != 0 and ("theatre.art.bg" in _out3 or "aggregator" in _out3))


# ---------------------------------------------------------------------------
# Test 8 (P2D Item 2): aggregator homepage gate in VLINKS and LINKS
# ---------------------------------------------------------------------------
print("\nP2D Item 2: aggregator homepage gate")

# VLINKS entry with programata.bg root URL (no path) must FAIL.
_vlink_homepage_prog = _json.dumps([["f0", "cinema0", "https://programata.bg"]])
_rc4, _out4 = _run_out(_prelim_html.replace("const VLINKS=[];",
                                            f"const VLINKS={_vlink_homepage_prog};"))
check("VLINKS programata.bg homepage (no path) exits non-zero",
      _rc4 != 0 and ("homepage" in _out4 or "aggregator" in _out4 or "empty" in _out4 or "path" in _out4))

# VLINKS entry with programata.bg root + trailing slash (/) must FAIL.
_vlink_homepage_slash = _json.dumps([["f0", "cinema0", "https://programata.bg/"]])
_rc5, _out5 = _run_out(_prelim_html.replace("const VLINKS=[];",
                                            f"const VLINKS={_vlink_homepage_slash};"))
check("VLINKS programata.bg homepage (root slash) exits non-zero",
      _rc5 != 0 and ("homepage" in _out5 or "aggregator" in _out5 or "empty" in _out5 or "path" in _out5))

# VLINKS entry with theatre.art.bg + query-only (e.g. ?city=20) must FAIL.
_vlink_homepage_query = _json.dumps([["f0", "cinema0", "https://theatre.art.bg/?city=20"]])
_rc6, _out6 = _run_out(_prelim_html.replace("const VLINKS=[];",
                                            f"const VLINKS={_vlink_homepage_query};"))
check("VLINKS theatre.art.bg query-only homepage exits non-zero",
      _rc6 != 0 and ("homepage" in _out6 or "aggregator" in _out6 or "empty" in _out6 or "path" in _out6))

# VLINKS with a real programata.bg film path still passes (not a homepage).
_vlink_real_path = _json.dumps([["f0", "cinema0", "https://www.programata.bg/film/abc-2026"]])
_rc7, _out7 = _run_out(_prelim_html.replace("const VLINKS=[];",
                                            f"const VLINKS={_vlink_real_path};"))
check("VLINKS programata.bg with real film path exits 0", _rc7 == 0)

# LINKS with theatre.art.bg homepage must FAIL.
# _minimal_html() already emits `const LINKS=[];` — just replace it.
_links_homepage = _json.dumps([["show-x", "https://theatre.art.bg"]])
_links_base_html = _minimal_html()
_rc8, _out8 = _run_out(_links_base_html.replace("const LINKS=[];",
                                                  f"const LINKS={_links_homepage};"))
check("LINKS theatre.art.bg homepage exits non-zero",
      _rc8 != 0 and ("homepage" in _out8 or "aggregator" in _out8 or "empty" in _out8 or "LINKS" in _out8))

# 5c: a show link naming one performance fails while the show has several upcoming
# (show0 has 2 in _bulk_performances); a show page, or a show with no upcoming, passes.
print("\n5c: LINKS never one performance's page")
for _u5 in ("https://www.nationaltheatre.bg/bg/predstavlenie/medeya/2026-12-05|20:00:00",
            "https://sofiatheatre.eu/program/881", "https://epaygo.bg/1205909474",
            "https://www.salzaismyah.bg/site/selector/3185",
            "http://theatre.art.bg/kupi-bilet.php?p=85913&id=2972&theatre=14&city=20",
            "https://toplocentrala.bg/program/performance/5sola?day=3",
            "https://natfiz.bg/event/vaal-2/"):
    _rc5c, _out5c = _run_out(_links_base_html.replace(
        "const LINKS=[];", f"const LINKS={_json.dumps([['show0', _u5]])};"))
    check(f"LINKS show0 -> {_u5[:45]}… exits non-zero", _rc5c != 0 and "5c LINKS" in _out5c)
for _id5, _u5 in (("show0", "https://www.nationaltheatre.bg/bg/predstavlenie/medeya"),
                  ("show-x", "https://sofiatheatre.eu/program/881"),
                  ("show0", "https://natfiz.bg/event/")):        # НАТФИЗ's event list: no one performance
    _rc5c, _out5c = _run_out(_links_base_html.replace(
        "const LINKS=[];", f"const LINKS={_json.dumps([[_id5, _u5]])};"))
    check(f"LINKS {_id5} -> {_u5[:45]} passes 5c", "5c LINKS" not in _out5c)

# LINKS with a real theatre.art.bg show page passes.
_links_real = _json.dumps([["show-x", "https://theatre.art.bg/spectakyl/show-x"]])
_rc9, _out9 = _run_out(_links_base_html.replace("const LINKS=[];",
                                                  f"const LINKS={_links_real};"))
check("LINKS theatre.art.bg with real show path exits 0", _rc9 == 0)


# ---------------------------------------------------------------------------
# Test 9 (P2D Item 1): AGGLINKS integrity checks
# ---------------------------------------------------------------------------
print("\nP2D AGGLINKS integrity")

# Helper: build a page with LINKS, VLINKS, PRELIM_FROM, and AGGLINKS set.
# Uses _prelim_html as the base (all cinema rows are preliminary-only).
_al_vlink_url = "https://www.programata.bg/film/test-film"
_al_vlink = _json.dumps([["f0", "cinema0", _al_vlink_url]])
_al_link_url = "https://theatre.art.bg/spectakyl/show-x"
_al_link = _json.dumps([["show-x", _al_link_url]])

def _al_page(agglinks_dict, vlinks=_al_vlink, links=_al_link):
    """Build a page with given AGGLINKS, VLINKS, and LINKS constants."""
    base = _prelim_html   # has PRELIM_FROM so all rows are preliminary
    base = base.replace("const VLINKS=[];", f"const VLINKS={vlinks};")
    base = base.replace("const LINKS=[];", f"const LINKS={links};")
    ag_js = f"const AGGLINKS={_json.dumps(agglinks_dict)};"
    # Inject AGGLINKS via extra_js pattern: append before SOFIA-DATA-END
    return base.replace("/* SOFIA-DATA-END */", f"{ag_js}\n/* SOFIA-DATA-END */")

# 9a: correct page (VLINKS + LINKS entries, hosts match, preliminary pair) → passes
_rc_al_ok, _out_al_ok = _run_out(_al_page({
    "f0|cinema0": "programata.bg",
    "show-x": "theatre.art.bg",
}))
check("AGGLINKS correct page exits 0", _rc_al_ok == 0)

# 9b: key with no corresponding VLINKS entry → fails
_rc_al_nolink, _out_al_nolink = _run_out(_al_page({"f99|cinema0": "programata.bg"}))
check("AGGLINKS key with no VLINKS entry exits non-zero",
      _rc_al_nolink != 0 and ("AGGLINKS" in _out_al_nolink or "key" in _out_al_nolink.lower()))

# 9c: host mismatch (AGGLINKS says programata.bg but URL is on theatre.art.bg) → fails
_al_mismatch_vlink = _json.dumps([["f0", "cinema0", "https://theatre.art.bg/show/123"]])
_rc_al_host, _out_al_host = _run_out(_al_page({"f0|cinema0": "programata.bg"}, vlinks=_al_mismatch_vlink))
check("AGGLINKS host mismatch exits non-zero",
      _rc_al_host != 0 and ("AGGLINKS" in _out_al_host or "host" in _out_al_host.lower()))

# 9d: confirmed pair in AGGLINKS → fails
# _confirmed_html has PRELIM_FROM set to far future so all cinema0 rows are confirmed.
_al_confirmed_vlink = _json.dumps([["f0", "cinema0", _al_vlink_url]])
_rc_al_conf, _out_al_conf = _run_out(
    _confirmed_html
    .replace("const VLINKS=[];", f"const VLINKS={_al_confirmed_vlink};")
    .replace("const LINKS=[];", f"const LINKS={_al_link};")
    .replace("/* SOFIA-DATA-END */",
             f'const AGGLINKS={_json.dumps({"f0|cinema0": "programata.bg"})};\n/* SOFIA-DATA-END */')
)
check("AGGLINKS confirmed pair exits non-zero",
      _rc_al_conf != 0 and ("AGGLINKS" in _out_al_conf or "confirmed" in _out_al_conf.lower()))

# 9e: unrecognised aggregator value → fails
_rc_al_badval, _out_al_badval = _run_out(_al_page({"f0|cinema0": "evil.com"}))
check("AGGLINKS unrecognised aggregator value exits non-zero",
      _rc_al_badval != 0 and ("AGGLINKS" in _out_al_badval or "aggregator" in _out_al_badval.lower()))


# ---------------------------------------------------------------------------
# P3A: PREMIERES integrity
# ---------------------------------------------------------------------------
print("\nP3A: PREMIERES integrity")

# Helper: build a page with a PREMIERES constant injected via extra_js
def _with_premieres(prem_dict, extra_prelim=None, extra_perfs=None, extra_st=None):
    """Minimal page with a custom PREMIERES constant (and optional overrides).

    PREMIERES is injected via extra_js; PRELIM_FROM is replaced in the template
    string so verify_build always sees exactly one declaration of each constant.

    When extra_prelim is given, all 6 bulk theatre IDs (th0-th5) are covered
    (far-future default) so the "theatres with performances but no PRELIM_FROM
    entry" gate does not fire on theatres the test does not care about.
    """
    prem_js = f"const PREMIERES={_json.dumps(prem_dict)};"
    pf = _json.dumps(extra_perfs) if extra_perfs is not None else None
    st = _json.dumps(extra_st) if extra_st is not None else None
    html = _minimal_html(
        extra_js=prem_js,
        performances_override=pf or "",
        showtimes_override=st or "",
    )
    if extra_prelim is not None:
        _far_future = (datetime.date.today() + datetime.timedelta(days=365)).isoformat()
        full_prelim = {f"th{i}": _far_future for i in range(6)}
        full_prelim.update(extra_prelim)
        html = html.replace(
            "const PRELIM_FROM={};",
            f"const PRELIM_FROM={_json.dumps(full_prelim)};",
        )
    return html

# Dates used in tests
_PREM_FUTURE = (datetime.date.today() + datetime.timedelta(days=5)).isoformat()
_PREM_PAST   = (datetime.date.today() - datetime.timedelta(days=2)).isoformat()
_PREM_PRE    = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()  # PRELIM_FROM

# PA-1: show: date in PERFORMANCES, before PRELIM_FROM → passes
_pa1_perfs = _json.loads(_bulk_performances())
_pa1_perfs.append(["show0", _PREM_FUTURE, "19:00", "Основна сцена", ""])
_pa1_rc, _pa1_out = _run_out(_with_premieres(
    {"show:show0": [_PREM_FUTURE]},
    extra_prelim={"th0": _PREM_PRE},
    extra_perfs=_pa1_perfs,
))
check("P3A PREMIERES show date in PERFS before PRELIM_FROM passes", _pa1_rc == 0)

# PA-2: show: date NOT in PERFORMANCES → fails
_pa2_rc, _pa2_out = _run_out(_with_premieres(
    {"show:show0": ["2099-01-01"]},
    extra_prelim={"th0": "2099-06-01"},
))
check("P3A PREMIERES show date missing from PERFORMANCES fails",
      _pa2_rc != 0 and ("PERFORMANCES" in _pa2_out or "integrity" in _pa2_out.lower()))

# PA-3: show: date on or after PRELIM_FROM → fails
_pa3_perfs = _json.loads(_bulk_performances())
_pa3_perfs.append(["show0", _PREM_FUTURE, "19:00", "Основна сцена", ""])
_pa3_prelim_date = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
_pa3_rc, _pa3_out = _run_out(_with_premieres(
    {"show:show0": [_PREM_FUTURE]},
    extra_prelim={"th0": _pa3_prelim_date},
    extra_perfs=_pa3_perfs,
))
check("P3A PREMIERES show date on or after PRELIM_FROM fails",
      _pa3_rc != 0 and ("PRELIM_FROM" in _pa3_out or "integrity" in _pa3_out.lower() or "preliminary" in _pa3_out.lower()))

# PA-4: film: key with SHOWTIMES row at cc-sofia → passes
# cc-sofia must appear in CINEMAS (for SHOWTIMES orphan check) and BOOKING, plus
# SHOWTIMES must have a row for that film at cc-sofia.
_pa4_cinemas_data = _json.loads(_bulk_cinemas())
_pa4_cinemas_data.append({"id": "cc-sofia", "name": "Cinema City София", "coverage": [_FUTURE]})
_pa4_booking_data = _json.loads(_bulk_booking())
_pa4_booking_data["cc-sofia"] = {"label": "Cinema City", "url": "https://www.cinemacity.bg/tickets"}
_pa4_st_data = _json.loads(_bulk_showtimes())
_pa4_st_data.append(["f0", "cc-sofia", _FUTURE, ["18:00"]])
_pa4_extra = f"const PREMIERES={_json.dumps({'film:f0': [_PREM_FUTURE]})};"
_pa4_html = _minimal_html(
    extra_js=_pa4_extra,
    showtimes_override=_json.dumps(_pa4_st_data),
)
# Patch CINEMAS and BOOKING in place (template uses _bulk_* exactly once each)
_pa4_html = _pa4_html.replace(
    f"const CINEMAS={_bulk_cinemas()};",
    f"const CINEMAS={_json.dumps(_pa4_cinemas_data)};",
)
_pa4_html = _pa4_html.replace(
    f"const BOOKING={_bulk_booking()};",
    f"const BOOKING={_json.dumps(_pa4_booking_data)};",
)
_pa4_rc, _pa4_out = _run_out(_pa4_html)
check("P3A PREMIERES film with CC SHOWTIMES passes", _pa4_rc == 0)

# PA-5: film: key with no SHOWTIMES row at CC → fails
_pa5_rc, _pa5_out = _run_out(_with_premieres({"film:f0": [_PREM_FUTURE]}))
check("P3A PREMIERES film without CC SHOWTIMES fails",
      _pa5_rc != 0 and ("SHOWTIMES" in _pa5_out or "cc-" in _pa5_out.lower() or "integrity" in _pa5_out.lower()))


# ---------------------------------------------------------------------------
# FESTMARK: a festival mark names only titles the page lists (owner, 2026-10-15)
# ---------------------------------------------------------------------------
print("\nFESTMARK: festival marks")
def _with_festmark(fm):
    return _minimal_html(extra_js=f"const FESTMARK={_json.dumps(fm, ensure_ascii=False)};")

_fm1_rc, _fm1_out = _run_out(_with_festmark(
    {"kinomania": {"bg": "Киномания", "en": "Kinomania", "films": ["f0", "f1"], "shows": ["show0"]}}))
check("FESTMARK naming listed films and a listed play passes", _fm1_rc == 0)
_fm2_rc, _fm2_out = _run_out(_with_festmark(
    {"kinomania": {"bg": "Киномания", "en": "Kinomania", "films": ["f0", "no-such-film"], "shows": []}}))
check("FESTMARK naming a film with no SHOWTIMES row fails", _fm2_rc != 0 and "FESTMARK" in _fm2_out)
_fm3_rc, _fm3_out = _run_out(_with_festmark({"kinomania": {"films": ["f0"]}}))
check("FESTMARK entry without its names fails", _fm3_rc != 0 and "FESTMARK" in _fm3_out)
_fm4_rc, _fm4_out = _run_out(_minimal_html())
check("a page without FESTMARK passes (marks from the listing titles alone)", _fm4_rc == 0)


# merged film ids (film_merges.json -> FILM_REDIRECT): the old id opens the kept film,
# and the duplicate card the merge removed must not come back
print("merged film ids (FILM_REDIRECT)")
_fr1_rc, _fr1_out = _run_out(_minimal_html(extra_js='const FILM_REDIRECT={"old-dup":"f0"};'))
check("a merged-away id that is gone from FILMS and SHOWTIMES passes", _fr1_rc == 0 and "FILM_REDIRECT: 1" in _fr1_out)
_fr2_rc, _fr2_out = _run_out(_minimal_html(extra_js='const FILM_REDIRECT={"f1":"f0"};'))
check("a merged-away id still listed fails", _fr2_rc != 0 and "merged-away film id" in _fr2_out)
_fr3_rc, _fr3_out = _run_out(_minimal_html(extra_js='const FILM_REDIRECT={"old-dup":"not-listed"};'))
check("…a kept film not listed now is only noted", _fr3_rc == 0 and "kept film is not listed" in _fr3_out)


# ---------------------------------------------------------------------------
# P3C: OG/Twitter meta, icon files, and share page spot checks (6a/6b/6c)
# ---------------------------------------------------------------------------
# These tests use SOFIA_ROOT to point verify_build at a controlled temp tree
# so we can test both positive and negative scenarios independently of the
# live worktree.

import shutil as _shutil
from PIL import Image as _PIL_Image_tv

sys.path.insert(0, str(ROOT / "scripts"))
import gen_share_pages as _GSP


def _share_html(kind: str, item_id: str, og_image: str = "https://image.tmdb.org/t/p/w500/test.jpg") -> str:
    """A share page as gen_share_pages.py writes it (the gate checks the real template)."""
    return _GSP._share_page(kind, item_id, f"Заглавие {item_id}", "", "Описание.", og_image,
                            _SITE_URL_FOR_TEST, image_w=500, image_h=750)


def _make_file_root(with_icons: bool = True,
                    film_ids_ok: list[str] | None = None,
                    film_ids_relative_og: list[str] | None = None,
                    show_ids_ok: list[str] | None = None,
                    film_dir_exists: bool = True,
                    film_pages: dict[str, str] | None = None) -> pathlib.Path:
    """Create a temp directory tree with icon and share-page fixtures.

    film_pages: {id: html} written as film/<id>/index.html verbatim (broken pages).
    Returns the path; caller is responsible for cleanup with shutil.rmtree.
    """
    root = pathlib.Path(tempfile.mkdtemp(prefix="sv_test_root_"))
    if with_icons:
        icons = root / "icons"
        icons.mkdir()
        for fname, sz in [("apple-touch-icon.png", 180),
                          ("icon-192.png", 192), ("icon-512.png", 512)]:
            img = _PIL_Image_tv.new("RGB", (sz, sz), color=(10, 10, 20))
            img.save(str(icons / fname))
    # Share pages with correct og:url and absolute og:image
    if film_ids_ok:
        for fid in film_ids_ok:
            p = root / "film" / fid
            p.mkdir(parents=True)
            (p / "index.html").write_text(_share_html("film", fid), encoding="utf-8")
    elif film_dir_exists:
        # Create an empty film/ dir so 6c's "directory exists" branch fires
        (root / "film").mkdir(parents=True)
    if film_ids_relative_og:
        for fid in film_ids_relative_og:
            p = root / "film" / fid
            p.mkdir(parents=True)
            (p / "index.html").write_text(_share_html("film", fid, "/share/share-preview.jpg"), encoding="utf-8")
    if show_ids_ok:
        for sid in show_ids_ok:
            p = root / "show" / sid
            p.mkdir(parents=True)
            (p / "index.html").write_text(_share_html("show", sid), encoding="utf-8")
    for fid, page in (film_pages or {}).items():
        p = root / "film" / fid
        p.mkdir(parents=True, exist_ok=True)
        (p / "index.html").write_text(page, encoding="utf-8")
    # Like csp.py leaves them: the CSP meta over each share page's one script.
    for _kind in ("film", "show", "event"):
        for _pg in (root / _kind).glob("*/index.html") if (root / _kind).is_dir() else []:
            _pg.write_text(_csp.stamp(_pg.read_text(encoding="utf-8"), kind="share", strict=False), encoding="utf-8")
    (root / "fonts").mkdir(exist_ok=True)
    (root / "fonts" / "fonts.css").write_text("/* test */\n", encoding="utf-8")
    return root

print("\nP3C: OG/Twitter meta and share page checks")

# 6a negative: page missing OG tags fails
_p3c_noOG_html = textwrap.dedent(f"""\
    <!doctype html><html><head><meta charset="utf-8"/></head><body>
    <script>/* SOFIA-DATA-START */
    const SNAPSHOT={{"window":{{"from":"2026-09-15","to":"{_WINDOW_TO}"}},"generated":"{_NOW_ISO}"}};
    const CINEMAS={_bulk_cinemas()};
    const FILMS={_bulk_films()};
    const SHOWTIMES={_bulk_showtimes()};
    const THEATRES={_bulk_theatres()};
    const SHOWS={_bulk_shows()};
    const PERFORMANCES={_bulk_performances()};
    const EVENTS=[];
    const BOOKING={_bulk_booking()};
    const TICKET_HUBS=[];
    const FILM_EXTRA={{}};
    const SHOW_EXTRA={{}};
    const TASTE_FILMS=[];
    const TASTE_SHOWS=[];
    const VENUE_UNTIL={{}};
    const LINKS=[];
    const VLINKS=[];
    const PRELIM_FROM={{}};
    /* SOFIA-DATA-END */</script>
    <script>/* SOFIA-POSTERS-START */
    const POSTERS={{}};
    const SHOWART={{}};
    const SYN_EN={_json.dumps({fid: "Synopsis." for fid in [f"f{{i}}" for i in range(20)]})};
    const TITLE_EN={_json.dumps({fid: f"Film {{fid}}" for fid in [f"f{{i}}" for i in range(20)]})};
    const FILMINFO={{}};
    /* SOFIA-POSTERS-END */</script>
    </body></html>
""")
_p3c_root_ok = _make_file_root(with_icons=True,
                                film_ids_ok=["test-film"],
                                show_ids_ok=["test-show"])
try:
    _p3c_noOG_rc, _p3c_noOG_out = _run_out(_p3c_noOG_html,
                                             extra_env={"SOFIA_ROOT": str(_p3c_root_ok)})
    check("missing OG tags fails",
          _p3c_noOG_rc != 0 and ("og:type" in _p3c_noOG_out or "OG/Twitter" in _p3c_noOG_out))
finally:
    _shutil.rmtree(str(_p3c_root_ok), ignore_errors=True)

# 6a negative: relative og:image fails
_p3c_rel_html = _minimal_html().replace(
    f'content="{_SITE_URL_FOR_TEST}/share/share-preview.jpg"',
    'content="/share/share-preview.jpg"',
)
_p3c_root_ok2 = _make_file_root(with_icons=True,
                                 film_ids_ok=["test-film"],
                                 show_ids_ok=["test-show"])
try:
    _p3c_rel_rc, _p3c_rel_out = _run_out(_p3c_rel_html,
                                          extra_env={"SOFIA_ROOT": str(_p3c_root_ok2)})
    check("relative og:image fails",
          _p3c_rel_rc != 0 and ("og:image" in _p3c_rel_out or "absolute" in _p3c_rel_out))
finally:
    _shutil.rmtree(str(_p3c_root_ok2), ignore_errors=True)

# 6c negative: missing share page for a listed film fails
# film/ dir exists with a dir but no index.html inside it
_p3c_root_miss = _make_file_root(with_icons=True,
                                  film_ids_ok=[],
                                  film_dir_exists=True,
                                  show_ids_ok=[])
_p3c_miss_fid = "missing-film"
(_p3c_root_miss / "film" / _p3c_miss_fid).mkdir(parents=True)
# No index.html created — the page is missing
_p3c_miss_rc, _p3c_miss_out = _run_out(_minimal_html(),
                                         extra_env={"SOFIA_ROOT": str(_p3c_root_miss)})
_shutil.rmtree(str(_p3c_root_miss), ignore_errors=True)
check("missing share page for a listed film fails",
      _p3c_miss_rc != 0 and ("share page missing" in _p3c_miss_out or "missing" in _p3c_miss_out))

# 6c negative: share page with relative og:image fails
_p3c_root_relshare = _make_file_root(with_icons=True,
                                      film_ids_relative_og=["rel-film"],
                                      show_ids_ok=[])
_p3c_relshare_rc, _p3c_relshare_out = _run_out(_minimal_html(),
                                                 extra_env={"SOFIA_ROOT": str(_p3c_root_relshare)})
_shutil.rmtree(str(_p3c_root_relshare), ignore_errors=True)
check("share page with relative og:image fails",
      _p3c_relshare_rc != 0 and ("og:image" in _p3c_relshare_out or "absolute" in _p3c_relshare_out))

# 6b/6c positive: good icons + good share pages passes
_p3c_root_full = _make_file_root(with_icons=True,
                                  film_ids_ok=["good-film"],
                                  show_ids_ok=["good-show"])
_p3c_good_rc = _run(_minimal_html(), skip_freshness=True,
                     extra_env={"SOFIA_ROOT": str(_p3c_root_full)})
_shutil.rmtree(str(_p3c_root_full), ignore_errors=True)
check("good icons + good share pages passes", _p3c_good_rc == 0)

# 6c (16 Oct 2026): every share page keeps link-preview fetchers on its own tags
print("\nShare pages: no meta refresh, a bot-aware redirect, the tags, a link")
_good = _share_html("film", "probe")
_sp_cases = {
    "meta refresh": (_good.replace("<script>", '<meta http-equiv="refresh" content="0; url=/?film=probe">\n<script>', 1),
                     "meta refresh"),
    "plain redirect": (_good.replace(_GSP.REDIRECT_JS, '/* SOFIA-SHARE */\nlocation.replace("/home/?film=probe");'),
                       "without skipping link-preview fetchers"),
    "no redirect": (_good.replace("<script>" + _GSP.REDIRECT_JS + "</script>", ""), "no redirect"),
    "no og:title": (_good.replace('property="og:title"', 'property="og:x"'), "og:title"),
    "no twitter:card": (_good.replace('content="summary_large_image"', 'content="summary"'), "twitter:card"),
    "no fallback link": (_good.replace('href="/home/?film=probe"', 'href="/"'), "without JavaScript"),
    "relative twitter:image": (_good.replace('name="twitter:image" content="https://', 'name="twitter:image" content="//'),
                               "twitter:image"),
}
for _label, (_page, _word) in _sp_cases.items():
    _root = _make_file_root(with_icons=True, film_ids_ok=["good-film"], show_ids_ok=["good-show"],
                            film_pages={"probe": _page})
    try:
        _rc, _out = _run_out(_minimal_html(), extra_env={"SOFIA_ROOT": str(_root)})
        check(f"share page with {_label} fails", _rc != 0 and _word in _out)
    finally:
        _shutil.rmtree(str(_root), ignore_errors=True)

# an event page from the generator passes; the generator writes no meta refresh at all
_root = _make_file_root(with_icons=True, film_ids_ok=["good-film"], show_ids_ok=["good-show"])
(_root / "event" / "probe-fest").mkdir(parents=True)
(_root / "event" / "probe-fest" / "index.html").write_text(_csp.stamp(_GSP._event_page(
    {"id": "probe-fest", "title": "Фестивал", "titleEn": "Festival", "from": "2026-10-17", "to": "2026-10-24",
     "blurbBg": "Описание."}, {}, {}, {}, {}, {}, {}, {}), kind="share"), encoding="utf-8")
try:
    _rc = _run(_minimal_html(), skip_freshness=True, extra_env={"SOFIA_ROOT": str(_root)})
    check("a generated event share page passes", _rc == 0)
finally:
    _shutil.rmtree(str(_root), ignore_errors=True)
check("the share page template has no meta refresh",
      "refresh" not in _good.lower() and "facebookexternalhit" in _good and "/?film=probe" in _good)


# ---------------------------------------------------------------------------
# P3C: SITE_URL in page JS matches site_config (check 6a2)
# ---------------------------------------------------------------------------
print("\nP3C: SITE_URL consistency check")

# Positive: correct SITE_URL matches site_config → passes
_p3c_su_ok_root = _make_file_root(with_icons=True,
                                   film_ids_ok=["test-film"],
                                   show_ids_ok=["test-show"])
try:
    _su_ok_rc = _run(_minimal_html(), skip_freshness=True,
                     extra_env={"SOFIA_ROOT": str(_p3c_su_ok_root)})
    check("correct SITE_URL in page JS passes", _su_ok_rc == 0)
finally:
    _shutil.rmtree(str(_p3c_su_ok_root), ignore_errors=True)

# Negative: unreplaced __SITE_URL__ placeholder → fails
_p3c_su_bad_root = _make_file_root(with_icons=True,
                                    film_ids_ok=["test-film"],
                                    show_ids_ok=["test-show"])
try:
    _su_ph_rc, _su_ph_out = _run_out(
        _minimal_html(site_url="__SITE_URL__"),
        extra_env={"SOFIA_ROOT": str(_p3c_su_bad_root)})
    check("unreplaced __SITE_URL__ placeholder fails",
          _su_ph_rc != 0 and ("SITE_URL" in _su_ph_out or "site_config" in _su_ph_out))
finally:
    _shutil.rmtree(str(_p3c_su_bad_root), ignore_errors=True)

# Negative: wrong SITE_URL value → fails
_p3c_su_mism_root = _make_file_root(with_icons=True,
                                     film_ids_ok=["test-film"],
                                     show_ids_ok=["test-show"])
try:
    _su_mism_rc, _su_mism_out = _run_out(
        _minimal_html(site_url="https://wrong.example.com"),
        extra_env={"SOFIA_ROOT": str(_p3c_su_mism_root)})
    check("mismatched SITE_URL fails",
          _su_mism_rc != 0 and ("SITE_URL" in _su_mism_out or "site_config" in _su_mism_out))
finally:
    _shutil.rmtree(str(_p3c_su_mism_root), ignore_errors=True)


# ---------------------------------------------------------------------------
# EVENTS_AUTO / EVENT_MEMBERS (fetch_events.py -> events.json -> inject_data.py)
# ---------------------------------------------------------------------------
print("\nEVENTS_AUTO: aggregator-listed events are well-formed")
_ev_from = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
_ev_to = (datetime.date.today() + datetime.timedelta(days=9)).isoformat()


def _ev_auto(**over):
    ev = {"id": "act-festival-p187545", "kind": "festival", "scope": "theatre", "status": "upcoming",
          "title": "ACT Фестивал за свободен театър", "titleEn": "ACT Festival", "from": _ev_from,
          "to": _ev_to, "g": ["#952343", "#23060E"], "blurbBg": "Фестивал.", "blurbEn": "Festival.",
          "tag": "СЛЕД 2 ДНИ", "source": "programata.bg",
          "url": "https://programata.bg/stsena/ne-se-prav%d1%9d-zapochva-16-izdanie-na-act/", "auto": True}
    ev.update(over)
    return {k: v for k, v in ev.items() if v is not None}


def _ev_page(events, members=None, seed="[]"):
    js = "const EVENTS_AUTO=" + _json.dumps(events, ensure_ascii=False) + ";"
    if members is not None:
        # each const on its own line, indented like the template, so dedent keeps them at column 0
        js += "\n        const EVENT_MEMBERS=" + _json.dumps(members, ensure_ascii=False) + ";"
    html = _minimal_html(extra_js=js)
    return html.replace("const EVENTS=[];", "const EVENTS=" + seed + ";", 1)


def _ev_fails(events, members=None, seed="[]", word="EVENTS_AUTO has"):
    rc, out = _run_out(_ev_page(events, members, seed))
    return rc != 0 and word in out


_rc, _out = _run_out(_ev_page([_ev_auto()], {"act-festival-p187545": ["show0"]}))
check("a well-formed auto event and its members pass", _rc == 0)
if _rc != 0:
    print("      " + "\n      ".join(_out.strip().splitlines()[-4:]))
check("a date that is not ISO fails", _ev_fails([_ev_auto(**{"from": "17.10.2026"})]))
check("from after to fails", _ev_fails([_ev_auto(**{"from": _ev_to, "to": _ev_from})]))
_past = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
check("an event that has ended fails", _ev_fails([_ev_auto(**{"from": _past, "to": _past})]))
check("an http (not https) source url fails", _ev_fails([_ev_auto(url="http://programata.bg/stsena/act/")]))
check("a source url off the allowlist fails", _ev_fails([_ev_auto(url="https://example.com/act/")]))
check("a lookalike host fails", _ev_fails([_ev_auto(url="https://programata.bg.evil.example/act/")]))
check("a sofialive.bg source url passes",
      _run_out(_ev_page([_ev_auto(url="https://www.sofialive.bg/arts/theater/x-2637121.html",
                                  source="sofialive.bg")]))[0] == 0)
check("duplicate ids fail", _ev_fails([_ev_auto(), _ev_auto(title="Друго")]))
check("an id the seed EVENTS already uses fails",
      _ev_fails([_ev_auto()], seed='[{"id":"act-festival-p187545","kind":"festival","scope":"theatre",'
                                   '"title":"ACT","titleEn":"ACT","from":"2026-10-17","to":"2026-10-24",'
                                   '"g":["#000000","#111111"]}]'))
check("an invalid scope fails", _ev_fails([_ev_auto(scope="music")]))
check("an invalid kind fails", _ev_fails([_ev_auto(kind="concert")]))
check("missing colours fail", _ev_fails([_ev_auto(g=None)]))
check("auto not true fails", _ev_fails([_ev_auto(auto=False)]))
check("Cyrillic in titleEn fails (English mode shows none)",
      _ev_fails([_ev_auto(titleEn="ACT Фестивал за свободен театър")]))
check("EVENT_MEMBERS naming no film or show fails",
      _ev_fails([_ev_auto()], {"act-festival-p187545": ["no-such-show"]}, word="EVENT_MEMBERS has"))
check("EVENT_MEMBERS for no such event fails",
      _ev_fails([_ev_auto()], {"no-such-event": ["show0"]}, word="EVENT_MEMBERS has"))
check("no EVENTS_AUTO at all is a note, not a failure", _run_out(_minimal_html())[0] == 0)


# ---------------------------------------------------------------------------
# EVENTART (fetch_event_posters.py -> event_posters.json + posters/ev-*)
# ---------------------------------------------------------------------------
print("\nEVENTART: event key art is re-hosted, exists and has an allowed source")
_ea_root = _make_file_root(with_icons=True, film_ids_ok=["test-film"], show_ids_ok=["test-show"])
(_ea_root / "posters").mkdir()
for _n in ("ev-act-festival-p187545.jpg", "ev-cinelibri.jpg"):
    _PIL_Image_tv.new("RGB", (800, 450), color=(150, 30, 40)).save(str(_ea_root / "posters" / _n), "JPEG")
_ea_rec = {"file": "posters/ev-act-festival-p187545.jpg", "via": "programata",
           "src": "https://programata.bg/wp-content/uploads/2026/10/act_fest_cover-1024x576.png",
           "page": "https://programata.bg/stsena/act/", "w": 1024, "h": 576, "to": _ev_to}
_ea_seed = ('[{"id":"cinelibri","kind":"festival","scope":"cinema","title":"Синелибри","titleEn":"CineLibri",'
            '"from":"2026-10-15","to":"2026-11-08","g":["#B3122D","#26040A"]}]')


def _ea_run(art, recs, seed="[]"):
    (_ea_root / "event_posters.json").write_text(_json.dumps({"events": recs}), encoding="utf-8")
    js = ("const EVENTS_AUTO=" + _json.dumps([_ev_auto()], ensure_ascii=False) + ";"
          + "\n        const EVENTART=" + _json.dumps(art) + ";")
    html = _minimal_html(extra_js=js).replace("const EVENTS=[];", "const EVENTS=" + seed + ";", 1)
    return _run_out(html, extra_env={"SOFIA_ROOT": str(_ea_root)})


def _ea_fails(art, recs, seed="[]"):
    rc, out = _ea_run(art, recs, seed)
    return rc != 0 and "EVENTART has" in out


try:
    _ok_art = {"act-festival-p187545": "posters/ev-act-festival-p187545.jpg"}
    _rc, _out = _ea_run(_ok_art, {"act-festival-p187545": _ea_rec})
    check("an auto event's programata art, re-hosted, passes", _rc == 0)
    if _rc != 0:
        print("      " + "\n      ".join(_out.strip().splitlines()[-4:]))
    _site_rec = {"file": "posters/ev-cinelibri.jpg", "via": "site", "page": "https://www.cinelibri.com/",
                 "src": "https://www.cinelibri.com/wp-content/uploads/2026/06/website-key-visual-2026.jpg"}
    check("a seed festival's art from its own site passes",
          _ea_run({"cinelibri": "posters/ev-cinelibri.jpg"}, {"cinelibri": _site_rec}, _ea_seed)[0] == 0)
    check("a missing file fails",
          _ea_fails({"act-festival-p187545": "posters/ev-gone.jpg"},
                    {"act-festival-p187545": dict(_ea_rec, file="posters/ev-gone.jpg")}))
    check("an entry for no event fails", _ea_fails({"no-such-event": _ok_art["act-festival-p187545"]},
                                                     {"no-such-event": _ea_rec}))
    check("an entry with no record in event_posters.json fails", _ea_fails(_ok_art, {}))
    check("a source that is not programata.bg (via programata) fails",
          _ea_fails(_ok_art, {"act-festival-p187545": dict(_ea_rec, src="https://example.com/act.jpg")}))
    check("a seed festival's art from another site fails",
          _ea_fails({"cinelibri": "posters/ev-cinelibri.jpg"},
                    {"cinelibri": dict(_site_rec, src="https://www.kinomania.bg/x.jpg")}, _ea_seed))
    check("a remote URL instead of a re-hosted file fails",
          _ea_fails({"act-festival-p187545": "https://programata.bg/act.png"},
                    {"act-festival-p187545": dict(_ea_rec, file="https://programata.bg/act.png")}))
    check("a file that is not a picture fails",
          (_ea_root / "posters" / "ev-text.jpg").write_text("<html>", encoding="utf-8") is not None
          and _ea_fails({"act-festival-p187545": "posters/ev-text.jpg"},
                        {"act-festival-p187545": dict(_ea_rec, file="posters/ev-text.jpg")}))
finally:
    _shutil.rmtree(str(_ea_root), ignore_errors=True)
# Legal pages and the cookie notice (6e)
# ---------------------------------------------------------------------------
# A page with the cookie notice (CONSENT_VERSION) gets the legal checks; a temp
# SOFIA_ROOT holds copies of this worktree's legal/ pages, edited per probe.
print("\nLegal pages: placeholders, TMDB logo, storage list, scripts, CSP, fonts")
import re
_LG_VERSION = re.search(r'(?m)^const CONSENT_VERSION="([^"]+)";',
                        (ROOT / "src" / "sofia-screen.artifact.html").read_text(encoding="utf-8")).group(1)
_LG_JS = (f'const CONSENT_VERSION="{_LG_VERSION}"; const LS="sofia-screen-v2"; const CONSENT_KEY="sofia-consent"; '
          'function _lgUse(){localStorage.getItem(LS);localStorage.setItem(CONSENT_KEY,"x");} '
          '/* links: href="legal/terms/" legal/en/ */')
_LG_CSP = ('<meta http-equiv="Content-Security-Policy" content="default-src \'self\'; '
           'script-src \'sha256-AAAA\'; img-src \'self\' https: data:; object-src \'none\'">')


import gen_legal_pages as _GLP  # noqa: E402
from site_config import GA_POLICY_DATE as _GLP_POLICY_DATE, OWNER_EMAIL, OWNER_NAME  # noqa: E402
_LG_JS += f' const OWNER_EMAIL="{OWNER_EMAIL}"; /* {OWNER_NAME["bg"]} {OWNER_NAME["en"]} */'


def _lg_write_legal(root, ga_id=""):
    """The six legal pages as gen_legal_pages.py and csp.py write them, with analytics off
    ("") or on for ga_id, whatever state this worktree's own build is in."""
    version = _LG_VERSION if not ga_id else max(_LG_VERSION, _GLP_POLICY_DATE)
    updated = {"terms": _GLP.TERMS_UPDATED, "privacy": version, "cookies": version}
    google = _GLP.uses_google_fonts()
    for doc in _GLP.DOCS:
        for lang in _GLP.LANGS:
            here, text = _GLP.page(doc, lang, updated[doc], google, ga_id)
            target = root / here / "index.html"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(_csp.stamp(text, kind=_csp.kind_of(target)), encoding="utf-8")




def _lg_root(logo=True, edit=None, ga_id=""):
    """A temp tree: icons, share pages, sw.js and the legal pages (analytics off, or on
    for ga_id)."""
    root = _make_file_root(with_icons=True, film_ids_ok=["lg-film"], show_ids_ok=["lg-show"])
    _lg_write_legal(root, ga_id)
    _shutil.copy(ROOT / "sw.js", root / "sw.js")
    if logo:
        (root / "icons" / "tmdb.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8")
    for p in (root / "legal").rglob("index.html"):
        t = p.read_text(encoding="utf-8")
        if logo and "/terms/" in str(p):
            t = t.replace('<div class="lg-attr">', '<div class="lg-attr"><img src="../../icons/tmdb.svg" alt="TMDB">', 1)
        if edit:
            t = edit(p.relative_to(root).as_posix(), t)
        p.write_text(t, encoding="utf-8")
    return root


def _lg_run(html_text, root, owner_ok="0"):
    try:
        return _run_out(html_text, extra_env={"SOFIA_ROOT": str(root), "SOFIA_OWNER_PENDING_OK": owner_ok})
    finally:
        _shutil.rmtree(str(root), ignore_errors=True)


_lg_page = _minimal_html(extra_js=_LG_JS)
_rc, _out = _lg_run(_lg_page, _lg_root())
check("complete legal pages pass", _rc == 0)
if _rc != 0:
    print("      " + "\n      ".join(_out.strip().splitlines()[-4:]))
_ph = lambda r, t: t.replace("</main>", "<p>{CONTACT_EMAIL}</p></main>") if r == "legal/privacy/index.html" else t
_rc, _out = _lg_run(_lg_page, _lg_root(edit=_ph))
check("a leftover {CONTACT_EMAIL} placeholder fails the gate", _rc != 0 and "{CONTACT_EMAIL}" in _out)
_rc, _out = _lg_run(_lg_page, _lg_root(edit=_ph), owner_ok="1")
check("a leftover placeholder fails even with SOFIA_OWNER_PENDING_OK=1", _rc != 0 and "{CONTACT_EMAIL}" in _out)
_gh = lambda r, t: (t.replace("</footer>", '<a href="https://github.com/someone/sofia-gleda/issues">GitHub</a></footer>')
                    if r == "legal/en/cookies/index.html" else t)
_rc, _out = _lg_run(_lg_page, _lg_root(edit=_gh))
check("a GitHub issues link on a legal page fails (the contact is the email alone)", _rc != 0 and "the contact is the email alone" in _out)
_rc, _out = _lg_run(_lg_page.replace("</body>", '<a href="https://github.com/someone/sofia-gleda">GitHub</a></body>'),
                    _lg_root())
check("a GitHub project link in the app fails", _rc != 0 and "the contact is the email alone" in _out)
_rc, _out = _lg_run(_lg_page, _lg_root(edit=lambda r, t: t.replace(OWNER_NAME["en"], "")
                                       if r == "legal/en/privacy/index.html" else t))
check("a legal page that does not name the owner fails", _rc != 0 and "legal/en/privacy/: does not name the owner" in _out)
_rc, _out = _lg_run(_lg_page.replace(OWNER_EMAIL, "x@example.com"), _lg_root())
check("an app footer with another contact email fails", _rc != 0 and "app's footer does not name the owner" in _out)
_rc, _out = _lg_run(_lg_page, _lg_root(logo=False))
check("a missing TMDB logo fails the gate", _rc != 0 and "owner input pending" in _out and "TMDB's logo is missing" in _out)
check("SOFIA_OWNER_PENDING_OK=1 turns the missing TMDB logo into a note",
      _lg_run(_lg_page, _lg_root(logo=False), owner_ok="1")[0] == 0)
_rc, _out = _lg_run(_lg_page.replace("</body>", "<p>{OPERATOR_NAME}</p></body>"), _lg_root())
check("a dropped placeholder ({OPERATOR_NAME}) fails", _rc != 0 and "OPERATOR_NAME" in _out)
_miss = _lg_root()
_shutil.rmtree(str(_miss / "legal" / "en" / "privacy"))
_rc, _out = _lg_run(_lg_page, _miss)
check("a missing legal page fails", _rc != 0 and "legal page missing: legal/en/privacy/" in _out)
_rc, _out = _lg_run(_lg_page, _lg_root(edit=lambda r, t: t.replace("</body>", "<script>1</script></body>")
                                       if r == "legal/terms/index.html" else t))
check("a script in a legal page fails", _rc != 0 and "carries a script" in _out)
_rc, _out = _lg_run(_lg_page, _lg_root(edit=lambda r, t: t.replace("<main", '<main onclick="x()"')
                                       if r == "legal/en/terms/index.html" else t))
check("an inline event handler in a legal page fails", _rc != 0 and "inline event handler" in _out)
_rc, _out = _lg_run(_lg_page.replace("function _lgUse(){", 'function _lgUse(){localStorage.setItem("sofia-new",1);'),
                    _lg_root())
check("a localStorage key the cookie policy does not list fails", _rc != 0 and "'sofia-new'" in _out)
_rc, _out = _lg_run(_lg_page.replace("function _lgUse(){", 'function _lgUse(){document.cookie="a=1";'), _lg_root())
check("a page that sets a cookie fails", _rc != 0 and "sets a cookie" in _out)
_rc, _out = _lg_run(_lg_page, _lg_root(edit=lambda r, t: t.replace(f'<time datetime="{_LG_VERSION}">',
                                                                 '<time datetime="2000-01-01">')))
check("policies dated other than CONSENT_VERSION fail", _rc != 0 and "CONSENT_VERSION" in _out)
_rc, _out = _lg_run(_lg_page, _lg_root(edit=lambda r, t: t.replace('rel="canonical" href="https://',
                                                                 'rel="canonical" href="http://')))
check("a canonical URL off SITE_URL fails", _rc != 0 and "canonical URL" in _out)
# The app page and the built legal pages both carry csp.py's policy (the legal pages narrow
# script-src to 'none'); each case below changes only the legal pages.
_CSP_META = re.compile(r'<meta http-equiv="Content-Security-Policy"[^>]*>\n?')
_rc, _out = _lg_run(_lg_page, _lg_root(edit=lambda r, t: _CSP_META.sub("", t)))
check("a CSP on the app but not on the legal pages fails", _rc != 0 and "Content-Security-Policy missing" in _out)
_rc, _out = _lg_run(_lg_page, _lg_root())
check("the same CSP (script-src narrowed to 'none') passes", _rc == 0)
if _rc != 0:
    print("      " + "\n      ".join(_out.strip().splitlines()[-3:]))
_rc, _out = _lg_run(_lg_page, _lg_root(edit=lambda r, t: _CSP_META.sub(
    lambda m: re.sub(r"img-src [^;\"]*", "img-src *", m.group(0)), t)))
check("a CSP that differs from the app's fails", _rc != 0 and "differs from the app's in img-src" in _out)
# the pages use the self-hosted fonts; a privacy policy that still names Google Fonts is out of step
_rc, _out = _lg_run(_lg_page, _lg_root(edit=lambda r, t: t.replace("</main>", "<p>Шрифтовете се зареждат от Google Fonts.</p></main>", 1)
                                       if "/privacy/" in r else t))
check("a privacy policy naming Google Fonts the pages no longer load fails", _rc != 0 and "Google Fonts" in _out)
check("a page without the cookie notice skips the legal checks", _run_out(_minimal_html())[0] == 0)

# Google Analytics 4 (scripts/site_config.py GA_MEASUREMENT_ID, here through the env override):
# the page's bootstrap, the config, the policies and the CSP agree, and gtag.js is never in the markup
print("\nGoogle Analytics: page, config, policies and CSP agree")
_GA_TID = "G-TEST000000"
_GA_ENV = {"SOFIA_GA_MEASUREMENT_ID": _GA_TID}
_ga_ver = max(_LG_VERSION, _GLP_POLICY_DATE)
_GA_JS = (_LG_JS.replace(f'const CONSENT_VERSION="{_LG_VERSION}";', f'const CONSENT_VERSION="{_ga_ver}";')
          + ' function gaStart(){var s=document.createElement("script");'
            's.src="https://www.googletagmanager.com/gtag/js?id="+window.SOFIA_GA;} consentRun("stats",gaStart);'
            ' function _gaClear(){document.cookie="_ga=; Max-Age=0; path=/";}')
_ga_page = _minimal_html(extra_js=_GA_JS).replace("</head>", _csp.ga_bootstrap(_GA_TID) + "</head>", 1)
def _lg_run_ga(html_text, root, env=_GA_ENV):
    try:
        return _run_out(html_text, extra_env=dict(env, SOFIA_ROOT=str(root), SOFIA_OWNER_PENDING_OK="0"))
    finally:
        _shutil.rmtree(str(root), ignore_errors=True)
_rc, _out = _lg_run_ga(_ga_page, _lg_root(ga_id=_GA_TID))
check("a page with analytics, its policies and the config agreeing pass", _rc == 0)
if _rc != 0:
    print("      " + "\n      ".join(_out.strip().splitlines()[-4:]))
check("its CSP allows gtag.js and Google's collection hosts, and nothing more of Google",
      "script-src" in _finish(_ga_page) and all(s in _finish(_ga_page) for s in (
          "https://www.googletagmanager.com; style-src",
          "connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com https://www.googletagmanager.com;",
          "https://*.google-analytics.com https://www.googletagmanager.com; font-src")))
check("a page without analytics gets none of Google's hosts in its CSP",
      "google" not in re.search(r'Content-Security-Policy" content="([^"]*)"', _finish(_lg_page)).group(1))
_rc, _out = _lg_run_ga(_ga_page, _lg_root())
check("analytics with policies that say nothing about it fails", _rc != 0 and "says nothing about Google Analytics" in _out)
_rc, _out = _lg_run_ga(_lg_page, _lg_root())
check("an ID in the config but none in the built page fails", _rc != 0 and "the page was built with none" in _out)
_rc, _out = _lg_run_ga(_ga_page, _lg_root(ga_id=_GA_TID), env={"SOFIA_GA_MEASUREMENT_ID": ""})
check("a page built with an ID while the config has none fails", _rc != 0 and "scripts/site_config.py says off" in _out)
_rc, _out = _lg_run_ga(_lg_page, _lg_root(ga_id=_GA_TID), env={"SOFIA_GA_MEASUREMENT_ID": ""})
check("policies describing analytics the page does not use fail", _rc != 0 and "describes Google Analytics" in _out)
_rc, _out = _lg_run_ga(_ga_page.replace("</body>", '<script async src="https://www.googletagmanager.com/gtag/js?id='
                                        + _GA_TID + '"></script></body>'), _lg_root(ga_id=_GA_TID))
check("gtag.js in the page's markup (before consent) fails", _rc != 0 and "only load after consent" in _out)
_rc, _out = _lg_run_ga(_ga_page.replace('consentRun("stats",gaStart);', "gaStart();"), _lg_root(ga_id=_GA_TID))
check("a loader not gated by consent fails", _rc != 0 and "no consent-gated loader" in _out)
_rc, _out = _lg_run_ga(_ga_page, _lg_root(ga_id=_GA_TID, edit=lambda r, t: t.replace("<code>_ga_TEST000000</code>", "<code>_gx</code>")
                                         if r == "legal/en/cookies/index.html" else t))
check("a cookie policy without the stream's _ga_<id> cookie fails", _rc != 0 and "_ga_TEST000000 is not listed" in _out)
_rc, _out = _lg_run_ga(_ga_page.replace("Max-Age=0", "Max-Age=60"), _lg_root(ga_id=_GA_TID))
check("a cookie the page sets itself (not a deletion) fails", _rc != 0 and "sets a cookie" in _out)
_rc, _out = _lg_run_ga(_ga_page, _lg_root(ga_id=_GA_TID), env={"SOFIA_GA_MEASUREMENT_ID": "UA-12345-1"})
check("a Measurement ID that is not G-XXXX fails", _rc != 0 and "GA Measurement ID" in _out)


# Security: the CSP meta, its hashes, the known scripts (scripts/csp.py)
# ---------------------------------------------------------------------------
print("\nsecurity: Content-Security-Policy and links")
_sec_root = _make_file_root(with_icons=True, film_ids_ok=["test-film"], show_ids_ok=["test-show"])
_sec_env = {"SOFIA_ROOT": str(_sec_root)}
try:
    _good = _finish(_minimal_html())
    _rc, _out = _run_out(_good, extra_env=_sec_env, finish=False)
    check("a stamped page passes the CSP checks", _rc == 0)
    if _rc:
        print("      " + "\n      ".join(_out.strip().splitlines()[-4:]))
    _rc, _out = _run_out(_csp.META_RE.sub("", _good), extra_env=_sec_env, finish=False)
    check("a page without the CSP meta fails", _rc != 0 and "Content-Security-Policy meta" in _out)
    _rc, _out = _run_out(_good.replace("const LINKS=[];", "const LINKS=[];const X=1;", 1),
                         extra_env=_sec_env, finish=False)
    check("a data edit after stamping (stale hash) fails", _rc != 0 and "script-src does not match" in _out)
    _inj = _minimal_html().replace("const LINKS=[];", 'const LINKS=[["x","</script><script>alert(1)//"]];', 1)
    _rc, _out = _run_out(_inj, extra_env=_sec_env)              # stamped non-strictly, as an attacker would want
    check("a value that closes the data script fails (data cut short + unknown script)",
          _rc != 0 and "ends before /* SOFIA-DATA-END */" in _out and "unknown inline script" in _out)
    _rc, _out = _run_out(_good.replace("</body>", "<script>alert(1)</script></body>", 1),
                         extra_env=_sec_env)
    check("an extra inline script (even with its hash allowed) fails", _rc != 0 and "unknown inline script" in _out)
    _rc, _out = _run_out(_good.replace("'unsafe-inline';", "'unsafe-inline' https:;", 1)
                         .replace("script-src ", "script-src 'unsafe-inline' ", 1), extra_env=_sec_env, finish=False)
    check("script-src 'unsafe-inline' fails", _rc != 0 and "script-src allows 'unsafe-inline'" in _out)
    _rc, _out = _run_out(_good.replace("object-src 'none'", "object-src *", 1), extra_env=_sec_env, finish=False)
    check("a weakened directive fails", _rc != 0 and "object-src" in _out)
    _rc, _out = _run_out(_good.replace('<meta name="referrer" content="strict-origin-when-cross-origin">', "", 1),
                         extra_env=_sec_env, finish=False)
    check("a page without the referrer policy fails", _rc != 0 and "referrer policy" in _out)
    _rc, _out = _run_out(_minimal_html().replace("</head>", '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Onest"></head>', 1),
                         extra_env=_sec_env)
    check("a page that loads Google Fonts fails", _rc != 0 and "fonts.googleapis.com" in _out)
    _rc, _out = _run_out(_minimal_html(extra_js='const A=`<a href="x" target="_blank" rel="noopener">`;'),
                         extra_env=_sec_env)
    check("a new-tab link without noreferrer fails", _rc != 0 and "noopener noreferrer" in _out)
    _rc, _out = _run_out(_minimal_html(extra_js='const B=`<img src="x" onerror="this.remove()">`;'),
                         extra_env=_sec_env)
    check("an inline event handler fails", _rc != 0 and "inline event handler" in _out)
    _rc, _out = _run_out(_minimal_html().replace('"id": "f0"', '"id": "f0\\"><img src=x>"', 1), extra_env=_sec_env)
    check("an id that is not a slug fails", _rc != 0 and "not slugs" in _out)
    _rc, _out = _run_out(_minimal_html().replace('["10:00"]', '["10:00<b>"]', 1), extra_env=_sec_env)
    check("a showtime that is not HH:MM fails", _rc != 0 and "not HH:MM" in _out)
    # a share page whose policy is missing or stale
    _sp = _sec_root / "film" / "test-film" / "index.html"
    _orig = _sp.read_text(encoding="utf-8")
    _sp.write_text(_csp.META_RE.sub("", _orig), encoding="utf-8")
    _rc, _out = _run_out(_good, extra_env=_sec_env, finish=False)
    check("a share page without its CSP meta fails", _rc != 0 and "share page(s) fail" in _out)
    # the script is the same on every page now (its target comes from the path, 16 Oct 2026),
    # so the edit goes into the script itself: its hash no longer matches the policy
    assert "location.replace(" in _orig
    _sp.write_text(_orig.replace("location.replace(", "location.assign(", 1), encoding="utf-8")
    _rc, _out = _run_out(_good, extra_env=_sec_env, finish=False)
    check("a share page with a stale hash fails", _rc != 0 and "share page(s) fail" in _out)
    _sp.write_text(_orig, encoding="utf-8")
finally:
    _shutil.rmtree(str(_sec_root), ignore_errors=True)

# csp.json_for_script keeps every value inside its script
_v = {"t": "</script><script>alert(1)</script><!-- x", "u": "https://a/b?c=<d>"}
_lit = _csp.json_for_script(_v)
check("json_for_script: no '<' survives", "<" not in _lit)
check("json_for_script: reads back identically", _json.loads(_lit) == _v)
try:
    _csp.stamp("<html><head><meta charset=\"utf-8\"></head><body><script>/* SOFIA-DATA-START */\n"
               "const X=\"</script><script>alert(1)</script>\";\n/* SOFIA-DATA-END */</script></body></html>")
    check("csp.stamp refuses a page whose data script was closed early", False)
except _csp.CSPError:
    check("csp.stamp refuses a page whose data script was closed early", True)


# ---------------------------------------------------------------------------
# Trailers (5a3) and the CSP's frame-src (6e)
# ---------------------------------------------------------------------------
print("\nTrailers: TMDBART v, the year guard, nothing from YouTube before the tap, frame-src")


def _tr_page(art, extra_js=""):
    return _minimal_html(extra_js=extra_js).replace(
        "const FILMINFO={};", "const FILMINFO={};\nconst TMDBART=" + _json.dumps(art) + ";", 1)


_tr_ok = {"f0": {"y": 2026, "v": {"k": "jxU8FU3o75A", "l": "en", "t": "Trailer"}},
          "f1": {"y": 2025, "v": {"k": "abc_DEF-123", "l": "bg", "t": "Teaser"}}}
_rc, _out = _run_out(_tr_page(_tr_ok))
check("the gate reads TMDBART and counts the trailers", "2 film(s) carry a trailer" in _out)
check("a trailer with an 11-character key, bg/en, Trailer/Teaser and the film's year (±1) passes", _rc == 0)
if _rc != 0:
    print("      " + "\n      ".join(_out.strip().splitlines()[-4:]))
for _name, _art in (("a key that is not a YouTube id fails", {"f0": {"y": 2026, "v": {"k": "jxU8FU3o75A/x", "l": "en", "t": "Trailer"}}}),
                    ("a language other than bg/en fails", {"f0": {"y": 2026, "v": {"k": "jxU8FU3o75A", "l": "de", "t": "Trailer"}}}),
                    ("a type other than Trailer/Teaser fails", {"f0": {"y": 2026, "v": {"k": "jxU8FU3o75A", "l": "en", "t": "Clip"}}}),
                    ("a TMDB year 26 years from the film's (a wrong match) fails", {"f0": {"y": 2000, "v": {"k": "jxU8FU3o75A", "l": "en", "t": "Trailer"}}}),
                    ("a trailer without TMDB's year fails", {"f0": {"v": {"k": "jxU8FU3o75A", "l": "en", "t": "Trailer"}}})):
    _rc, _out = _run_out(_tr_page(_art))
    check(_name, _rc != 0 and "trailer(s) that must not ship" in _out)
_rc, _out = _run_out(_tr_page(_tr_ok, extra_js='const X="https://i.ytimg.com/vi/jxU8FU3o75A/hqdefault.jpg";'))
check("a YouTube thumbnail in the page (a Google request before the tap) fails",
      _rc != 0 and "nothing from YouTube or Google may load before the play button" in _out)
_rc, _out = _run_out(_tr_page(_tr_ok, extra_js='const Y="https://www.youtube.com/embed/";'))
check("the tracking embed host (www.youtube.com/embed) instead of youtube-nocookie fails",
      _rc != 0 and "www.youtube.com/embed" in _out)
_rc, _out = _run_out(_tr_page({"f0": {"y": 2026, "nb": {"Roger Deakins": "Роджър Дийкинс"}}}))
check("TMDB's Bulgarian person names pass", _rc == 0)
for _name, _nb in (("a Russian form (ы/э) as a Bulgarian name fails", {"Scott Teems": "Скотт Тимс Мэйсон"}),
                   ("a Latin name as a Bulgarian name fails", {"Leigh Whannell": "Leigh Whannell"})):
    _rc, _out = _run_out(_tr_page({"f0": {"y": 2026, "nb": _nb}}))
    check(_name, _rc != 0 and "not Bulgarian Cyrillic" in _out)
_tr_stamped = _finish(_tr_page(_tr_ok))
check("the page's CSP allows exactly one frame host, www.youtube-nocookie.com",
      "frame-src https://www.youtube-nocookie.com;" in _tr_stamped)
_rc, _out = _run_out(_tr_stamped.replace("; frame-src https://www.youtube-nocookie.com", ""), finish=False)
check("a CSP without frame-src (the player would be blocked) fails", _rc != 0 and "frame-src" in _out)
_rc, _out = _run_out(_tr_stamped.replace("frame-src https://www.youtube-nocookie.com",
                                         "frame-src https://www.youtube-nocookie.com https://www.youtube.com"), finish=False)
check("a CSP that also allows www.youtube.com frames fails", _rc != 0 and "frame-src" in _out)

# ---------------------------------------------------------------------------
# 5a4: a shipped TMDB match is the venue's film (2026-10-28, Everest / The Departed)
# ---------------------------------------------------------------------------
print("5a4: TMDB identity — the venue's facts, a premiere, part of a title")
_noyear = lambda html: html.replace('"genres": []}, {"id": "f1"', '"genres": [], "year": null}, {"id": "f1"', 1)
_fi = lambda html, fi: html.replace("const FILMINFO={};", "const FILMINFO=" + _json.dumps(fi) + ";", 1)
_rc, _out = _run_out(_fi(_tr_page({"f0": {"y": 2026, "en": "Loving", "dir": "Jeff Nichols"}}),
                         {"f0": {"dir": "Родриго Сорогойен"}}))
check("a match whose director the venue contradicts (Обич / Loving) fails 5a4",
      _rc != 0 and "5a4 TMDB identity" in _out and "director" in _out)
_rc, _out = _run_out(_fi(_tr_page({"f0": {"y": 2026, "en": "Film 0", "dir": "Jeff Nichols"}}),
                         {"f0": {"dir": "Джеф Никълс"}}))
check("…the same director in Cyrillic passes", "5a4" not in _out)
_rc, _out = _run_out(_tr_page({"f0": {"y": 2026, "en": "Film 0", "g": ["Драма"]}}).replace(
    '"genres": []}, {"id": "f1"', '"genres": ["Документален"]}, {"id": "f1"', 1))
check("a documentary matched to a drama fails 5a4", _rc != 0 and "5a4" in _out and "documentary" in _out)
_prem = 'const PREMIERES={"film:f0":["2026-10-30"]};'
_rc, _out = _run_out(_noyear(_tr_page({"f0": {"y": 2022, "en": "Beast"}}, extra_js=_prem)))
check("a film premiering now matched to a 2022 film, with no venue year, is reported by 5a4 but does not "
      "fail the gate (a re-release looks the same; Звярът / Beast)",
      "premieres 2026-10-30" in _out and "match(es) the venue contradicts" not in _out)
_rc, _out = _run_out(_noyear(_tr_page({"f0": {"y": 2024, "en": "Film 0"}}, extra_js=_prem)))
check("…a two-year-old film premiering here passes (a Bulgarian release lags)", "5a4" not in _out)
_rc, _out = _run_out(_tr_page({"f0": {"y": 2010, "en": "Arrietty"}}, extra_js=_prem).replace(
    '"genres": []}, {"id": "f1"', '"genres": [], "year": 2012}, {"id": "f1"', 1))
check("…a re-release whose venue prints its own year (2012 for a 2010 film) passes", "5a4" not in _out)
_r5a4 = _make_file_root(with_icons=True)
try:
    (_r5a4 / "tmdb_films.json").write_text(_json.dumps({"f0": {
        "matched": True, "via": "bg-BG", "q": "0", "tbg": "Нещо друго", "original_title": "Something Else"}}),
        encoding="utf-8")
    _rc, _out = _run_out(_noyear(_tr_page({"f0": {"y": 2006, "en": "The Departed"}})),
                         extra_env={"SOFIA_ROOT": str(_r5a4)})
    check("a match found on part of the BG title that TMDB's title lacks fails 5a4 (ЕВЕРЕСТ: / The Departed)",
          "5a4" in _out and "part of the title" in _out)
    (_r5a4 / "tmdb_films.json").write_text(_json.dumps({"f0": {
        "matched": True, "via": "bg-BG", "q": "0", "tbg": "Филм 0: Завръщането"}}), encoding="utf-8")
    _rc, _out = _run_out(_noyear(_tr_page({"f0": {"y": 2006, "en": "Film 0"}})),
                         extra_env={"SOFIA_ROOT": str(_r5a4)})
    check("…TMDB's own title keeping the lost words passes", "5a4" not in _out)
finally:
    import shutil as _sh5a4
    _sh5a4.rmtree(_r5a4, ignore_errors=True)

_rc, _out = _run_out(_noyear(_tr_page({"f0": {"y": 2019, "en": "Avengers: Endgame"}}, extra_js=_prem)).replace(
    '"bg": ' + _json.dumps("Филм 0"), '"bg": ' + _json.dumps("Филм 0 – Специално издание"), 1))
check("…a premiering title marked as a re-release ('– Специално издание') matched to its 2019 film is not reported",
      "5a4" not in _out)
_rc, _out = _run_out(_tr_page({"f0": {"y": 2019, "en": "Avengers: Endgame"}}).replace(
    '"bg": ' + _json.dumps("Филм 0") + ', "en": "Film 0", "year": 2026', '"bg": ' + _json.dumps("Филм 0 – Специално издание") + ', "en": "", "year": 2026', 1))
check("…nor failed when the venue prints the re-release year (2026) for the 2019 film", "5a4" not in _out)
_rc, _out = _run_out(_tr_page({"f0": {"y": 2019, "en": "Avengers: Endgame"}}).replace(
    '"bg": ' + _json.dumps("Филм 0") + ', "en": "Film 0", "year": 2026', '"bg": ' + _json.dumps("Филм 0") + ', "en": "", "year": 2026', 1))
check("…the same match without the marker (2026 vs 2019) still fails 5a4", _rc != 0 and "5a4 TMDB identity" in _out)

# ---------------------------------------------------------------------------
# 5c3: titles shown in BG mode without a Bulgarian form (a report, never a failure)
# ---------------------------------------------------------------------------
print("5c3: BG-mode titles without a Bulgarian form")
_bgt_page = _tr_page({"f2": {"en": "Street Fighter"}, "f3": {"en": "Original Name", "tb": "Българско име"}}).replace(
    '"bg": ' + _json.dumps("Филм 1") + ', "en": "Film 1"', '"bg": "Street Fighter", "en": ""', 1).replace(
    '"bg": ' + _json.dumps("Филм 2") + ', "en": "Film 2"', '"bg": "Street Fighter", "en": "Street Fighter"', 1).replace(
    '"bg": ' + _json.dumps("Филм 3") + ', "en": "Film 3"', '"bg": "Festival Listing Name", "en": ""', 1).replace(
    '"title": ' + _json.dumps("Спектакъл 1"), '"title": "Prima Facie"', 1)
_rc, _out = _run_out(_bgt_page)
_bgl = next((l for l in _out.splitlines() if l.startswith("BG_TITLES ")), "")
_bgj = _json.loads(_bgl.split(" ", 1)[1]) if _bgl else {}
check("the gate prints one BG_TITLES line and a 5c3 note, and does not fail on it",
      bool(_bgl) and "5c3 BG mode:" in _out and "5c3" not in "".join(
          l for l in _out.splitlines() if "FAIL" in l or "problem" in l.lower()))
check("…a Latin venue title (film and play) is listed; English FILMS.en is no longer what BG mode shows",
      sorted(t.split("|")[0] for t in _bgj.get("titles", [])) == ["film:f1", "film:f2", "show:show1"])
check("…TMDB's bg-BG title (tb) replaces a Latin venue title that is not the film's international one",
      _bgj.get("count") == 3 and not any(t.startswith("film:f3|") for t in _bgj.get("titles", [])))
import importlib as _il_rf
sys.path.insert(0, str(ROOT / "scripts"))
_RF = _il_rf.import_module("refresh_all")
check("refresh_all keeps the BG_TITLES line in build_report.json (bg_titles)",
      _RF.bg_titles_of("x\nBG_TITLES {\"count\": 2, \"titles\": [\"film:a|A|v\"]}\nall checks passed")
      == {"count": 2, "titles": ["film:a|A|v"]})

# ---------------------------------------------------------------------------
# 5a: ids are lower-case ASCII slugs; local poster paths pass the browser's rule
# ---------------------------------------------------------------------------
print("5a: ASCII ids and loadable poster paths")
_base5a = _minimal_html()
_rc, _out = _run_out(_base5a.replace('"id": "show3"', '"id": "showк3"', 1)
                     .replace('["show3",', '["showк3",'))
check("a non-ASCII SHOWS id fails 5a ids", _rc != 0 and "5a ids" in _out)
_rc, _out = _run_out(_base5a.replace("const SHOWART={};", 'const SHOWART={"show1":"posters/show1 x.jpg"};'))
check("a SHOWART path the JS safeImg rule refuses fails 5a", _rc != 0 and "safeImg" in _out)
_rc, _out = _run_out(_base5a.replace("const SHOWART={};", 'const SHOWART={"show1":"posters/no-such-file-5a.jpg"};'))
check("a SHOWART path that is not on disk fails 5a", _rc != 0 and "not on disk" in _out)
# The gate's copy of the browser rule is the browser's rule, character for character.
import re as _re5a
_art = (ROOT / "src" / "sofia-screen.artifact.html").read_text(encoding="utf-8")
_m5a = _re5a.search(r"const safeImg=.*?return /(\^\[[^\n]*?\]\+\$)/\.test\(s\)", _art, _re5a.S)
_vb = (ROOT / "scripts" / "posterpolicy.py").read_text(encoding="utf-8")
_m5b = _re5a.search(r'^JS_SAFEIMG_PATH = r"(.*)"$', _vb, _re5a.M)
check("posterpolicy's JS_SAFEIMG_PATH (used by verify_build 5a/5c) equals the regex in safeImg()",
      bool(_m5a and _m5b) and _m5a.group(1) == _m5b.group(1))

# ---------------------------------------------------------------------------
# 5c2: poster coverage of the upcoming titles: the TRUE number (own image)
# ---------------------------------------------------------------------------
print("5c2: poster coverage (own image)")
_cov_shows = [{"id": f"show{i}", "title": f"Спектакъл {i}", "titleEn": f"Show {i}", "theatre": f"th{i % 6}"}
              for i in range(120)]
_cov_perfs = [[f"show{i}", (datetime.date.today() + datetime.timedelta(days=1 + i // 4)).isoformat(),
               ["10:00", "14:00", "18:00", "20:00"][i % 4], "Основна сцена", ""] for i in range(120)]
_cov_base = (_minimal_html(performances_override=_json.dumps(_cov_perfs))
             .replace("const SHOWS=" + _bulk_shows() + ";", "const SHOWS=" + _json.dumps(_cov_shows) + ";"))
_all_art = {f"show{i}": f"https://theatre.peakview.bg/theatre/photos/BIG{i}PLAKAT.jpg" for i in range(120)}
_cov_root = pathlib.Path(tempfile.mkdtemp(prefix="sg5c2-"))
(_cov_root / "poster_sources.json").write_text(_json.dumps({"shows": {
    k: {"img": v, "page": f"https://theatre.art.bg/x_{i}_14_20", "kind": "poster"}
    for i, (k, v) in enumerate(_all_art.items())}}), encoding="utf-8")
_cov_env = {"SOFIA_POSTER_SOURCES": str(_cov_root / "poster_sources.json"),
            "SOFIA_BUILD_REPORT": str(_cov_root / "no-build-report.json")}   # no comparison point
_rc, _out = _run_out(_cov_base.replace("const SHOWART={};", "const SHOWART=" + _json.dumps(_all_art) + ";"), _cov_env)
check("every upcoming show with its own-page poster on record passes and prints POSTER_COVERAGE 120/120",
      _rc == 0 and '"upcoming": 120' in _out and '"with": 120' in _out and '"metric": "own-page"' in _out)
_some_art = dict(list(_all_art.items())[:112])
_rc, _out = _run_out(_cov_base.replace("const SHOWART={};", "const SHOWART=" + _json.dumps(_some_art) + ";"), _cov_env)
check("coverage below the bar, above the 90 % floor (112/120) is a 5c2 WARNING, not a failure: posters never "
      "block fresh programmes",
      _rc == 0 and "warning: 5c2 poster coverage (plays, own image): 112/120" in _out
      and "below 95 %" in _out and "NOT safe to publish" not in _out)
# Regression, the nightly refresh of 2026-11-05 (run 41957621867): plays at 505/532
# (94.9 %), 0.1 point under the bar, failed the gate and held back every venue's
# fresh programme. The same shortfall must publish, with the warning.
_cov_shows_r = [{"id": f"show{i}", "title": f"Спектакъл {i}", "titleEn": f"Show {i}", "theatre": f"th{i % 6}"}
                for i in range(532)]
_cov_perfs_r = [[f"show{i}", (datetime.date.today() + datetime.timedelta(days=1 + i // 20)).isoformat(),
                 f"{10 + i % 12:02d}:{(i // 12) % 60:02d}", "Основна сцена", ""] for i in range(532)]
_cov_base_r = (_minimal_html(performances_override=_json.dumps(_cov_perfs_r))
               .replace("const SHOWS=" + _bulk_shows() + ";", "const SHOWS=" + _json.dumps(_cov_shows_r) + ";"))
_art_r = {f"show{i}": f"https://theatre.peakview.bg/theatre/photos/BIG{i}PLAKAT.jpg" for i in range(505)}
_cov_root_r = pathlib.Path(tempfile.mkdtemp(prefix="sg5c2r-"))
(_cov_root_r / "poster_sources.json").write_text(_json.dumps({"shows": {
    k: {"img": v, "page": f"https://theatre.art.bg/x_{i}_14_20", "kind": "poster"}
    for i, (k, v) in enumerate(_art_r.items())}}), encoding="utf-8")
_rc, _out = _run_out(_cov_base_r.replace("const SHOWART={};", "const SHOWART=" + _json.dumps(_art_r) + ";"),
                     {"SOFIA_POSTER_SOURCES": str(_cov_root_r / "poster_sources.json"),
                      "SOFIA_BUILD_REPORT": str(_cov_root_r / "no-build-report.json")})
check("regression 2026-11-05: plays 505/532 (94.9 %) pass the gate with a 5c2 warning",
      _rc == 0 and "505/532 (94.9 %)" in _out and "warning: 5c2" in _out)
if _rc != 0:
    print("\n".join(l for l in _out.splitlines() if "✗" in l)[:600])
check("…refresh_all copies the gate's warning lines into health.json (level warning) and build_report",
      _RF.gate_warnings_of(_out) and all("5c2" in w for w in _RF.gate_warnings_of(_out)))
_hj_r = _cov_root_r / "health.json"
_hj_r.write_text(_json.dumps([{"level": "warning", "venue": "publish-gate", "message": "old"},
                              {"level": "error", "venue": "cineland", "message": "x"}]), encoding="utf-8")
_RF.add_gate_warnings(_hj_r, _RF.gate_warnings_of(_out))
_hj_rd = _json.loads(_hj_r.read_text(encoding="utf-8"))
check("…health.json: the old gate entry replaced, the venue entries kept",
      [(e["level"], e["venue"]) for e in _hj_rd] == [("error", "cineland"), ("warning", "publish-gate")]
      and "505/532" in _hj_rd[-1]["message"])
_bad_art = dict(_all_art, show5="posters/show5 x.jpg")
_rc, _out = _run_out(_cov_base.replace("const SHOWART={};", "const SHOWART=" + _json.dumps(_bad_art) + ";"), _cov_env)
check("…a path the browser refuses counts as missing", '"with": 119' in _out)
_unrec = dict(_all_art, **{f"show{i}": f"https://theatre.peakview.bg/theatre/photos/BIG{i}OTHER.jpg" for i in range(10)})
_rc, _out = _run_out(_cov_base.replace("const SHOWART={};", "const SHOWART=" + _json.dumps(_unrec) + ";"), _cov_env)
check("…an image with no record of the title's page it came from does not count, though it displays "
      "(the 2026-11-04 bug: 521/526 counted, stage photos and another play's photo included)",
      _rc == 0 and '"with": 110' in _out and "120/120 display some image" in _out
      and "unverified" in _out and "warning: 5c2" in _out)

# The hard floor and the collapse rule (owner 2026-11-05: only a collapse blocks).
_rc, _out = _run_out(_cov_base.replace("const SHOWART={};", "const SHOWART="
                                       + _json.dumps(dict(list(_all_art.items())[:84])) + ";"), _cov_env)
check("coverage of 84/120 (70 %) is below the 90 % floor: 5c2 FAILS the gate (a dead poster source)",
      _rc != 0 and "84/120 (70.0 %)" in _out and "below the 90 % floor" in _out)
# Owner 2026-11-05: the hard floor is 90 %. 89 % fails; 90.0 % and 94.9 % warn and publish.
_rc, _out = _run_out(_cov_base.replace("const SHOWART={};", "const SHOWART="
                                       + _json.dumps(dict(list(_all_art.items())[:107])) + ";"), _cov_env)
check("coverage of 107/120 (89.2 %) is below the 90 % floor: 5c2 FAILS the gate",
      _rc != 0 and "107/120 (89.2 %)" in _out and "below the 90 % floor" in _out)
_rc, _out = _run_out(_cov_base.replace("const SHOWART={};", "const SHOWART="
                                       + _json.dumps(dict(list(_all_art.items())[:108])) + ";"), _cov_env)
check("coverage of 108/120 (exactly 90.0 %) is on the floor: a 5c2 WARNING, the page publishes",
      _rc == 0 and "108/120 (90.0 %)" in _out and "warning: 5c2" in _out and "below 95 %" in _out
      and "floor" not in _out)
# Опера и балет: its productions are their own 5c2 metric, never the plays' floor (a hidden
# surface must not stop Кино and Театър publishing), and the DESIGN_SPEC §5.6 rail gate.
_op_cov_shows = [{"id": f"opera{i}", "title": f"Опера {i}", "titleEn": "", "theatre": "opera", "genres": ["Опера"]}
                 for i in range(40)]
_op_cov_perfs = [[f"opera{i}", (datetime.date.today() + datetime.timedelta(days=1 + i // 4)).isoformat(),
                  ["11:00", "16:00", "19:00", "19:30"][i % 4], "Голяма зрителна зала", ""] for i in range(40)]
_op_cov_page = (_minimal_html(performances_override=_json.dumps(_cov_perfs + _op_cov_perfs))
                .replace("const SHOWS=" + _bulk_shows() + ";", "const SHOWS=" + _json.dumps(_cov_shows + _op_cov_shows) + ";")
                .replace("const SHOWART={};", "const SHOWART=" + _json.dumps(_all_art) + ";"))
_rc, _out = _run_out(_op_cov_page, _cov_env)
check("5c2: 40 opera productions with no image leave the plays' metric alone (120/120) and do not fail the gate "
      "(Опера и балет hidden)",
      _rc == 0 and "poster coverage (plays, own image): 120/120" in _out
      and "warning: 5c2 poster coverage (opera, own image): 0/40" in _out and "NOT safe to publish" not in _out)
check("…the opera's own number is in POSTER_COVERAGE", '"opera": {"missing": [' in _out and '"upcoming": 40' in _out)
check("…hidden, the §5.6 rail gate is a note naming the rail, not a failure",
      'opera rail "opera": 10 of 10 cards would be typographic art' in _out
      and "must pass before OPERA_ON is flipped" in _out and "✗" not in "".join(
          l for l in _out.splitlines() if "opera rail" in l))
_op_shown_page = _minimal_html(extra_js=r"const OPERA_ON=/[?&]opera=1\b/.test(location.search)||true;", performances_override=_json.dumps(_cov_perfs + _op_cov_perfs)).replace(
    "const SHOWS=" + _bulk_shows() + ";", "const SHOWS=" + _json.dumps(_cov_shows + _op_cov_shows) + ";").replace(
    "const SHOWART={};", "const SHOWART=" + _json.dumps(_all_art) + ";")
_rc, _out = _run_out(_op_shown_page, _cov_env)
check("…shown (OPERA_ON true), a rail with more than 25 % typographic cards is a WARNING (health.json): "
      "one rail without posters never freezes the nightly refresh",
      _rc == 0 and 'warning: 5c2 opera rail "opera": 10 of 10 cards would be typographic art (over 25 %' in _out)
_rc, _out = _run_out(_op_cov_page, dict(_cov_env, SOFIA_OPERA_READINESS="1"))
check("…the pre-flip readiness check (SOFIA_OPERA_READINESS=1) FAILS on that rail",
      _rc != 0 and 'opera rail "opera": 10 of 10 cards would be typographic art (over 25 %' in _out)
_op_art = dict(_all_art, **{f"opera{i}": f"https://www.operasofia.bg/uploads/events/{1000 + i}.png" for i in range(8)})
_rc, _out = _run_out(_op_shown_page.replace("const SHOWART=" + _json.dumps(_all_art) + ";",
                                            "const SHOWART=" + _json.dumps(_op_art) + ";"), _cov_env)
check("…8 of the rail's first 10 with an image (2 typographic = 20 %) pass the rail gate",
      "opera rail" not in _out)
# A 150-show page: steps of 3 shows are 2 points.
_cov_shows_b = [{"id": f"show{i}", "title": f"Спектакъл {i}", "titleEn": f"Show {i}", "theatre": f"th{i % 6}"}
                for i in range(150)]
_cov_perfs_b = [[f"show{i}", (datetime.date.today() + datetime.timedelta(days=1 + i // 6)).isoformat(),
                 ["10:00", "14:00", "18:00", "20:00"][i % 4], "Основна сцена", ""] for i in range(150)]
_cov_base_b = (_minimal_html(performances_override=_json.dumps(_cov_perfs_b))
               .replace("const SHOWS=" + _bulk_shows() + ";", "const SHOWS=" + _json.dumps(_cov_shows_b) + ";"))
_art_b = {f"show{i}": f"https://theatre.peakview.bg/theatre/photos/BIG{i}PLAKAT.jpg" for i in range(150)}
_cov_root_b = pathlib.Path(tempfile.mkdtemp(prefix="sg5c2b-"))
(_cov_root_b / "poster_sources.json").write_text(_json.dumps({"shows": {
    k: {"img": v, "page": f"https://theatre.art.bg/x_{i}_14_20", "kind": "poster"}
    for i, (k, v) in enumerate(_art_b.items())}}), encoding="utf-8")
_br_b = _cov_root_b / "build_report.json"


def _cov_run_b(n_with, report):
    """The 150-show page with `n_with` own posters against build_report["posters"] = report."""
    _br_b.write_text(_json.dumps({"posters": report}), encoding="utf-8")
    return _run_out(_cov_base_b.replace("const SHOWART={};", "const SHOWART="
                                        + _json.dumps(dict(list(_art_b.items())[:n_with])) + ";"),
                    {"SOFIA_POSTER_SOURCES": str(_cov_root_b / "poster_sources.json"),
                     "SOFIA_BUILD_REPORT": str(_br_b)})


_rc, _out = _cov_run_b(126, {"metric": "own-page", "upcoming": 150, "with": 126, "baseline": {"plays": 100.0}})
check("a 16-point drop against the baseline (100 % -> 84 %) FAILS the gate, though the last build "
      "had the same 84 % (the comparison point no longer slides down)",
      _rc != 0 and "126/150 (84.0 %)" in _out and "down 16.0 points against the baseline" in _out)
_rc, _out = _cov_run_b(126, {"metric": "own-page", "upcoming": 150, "with": 150})
check("…an older build_report.json without \"baseline\" falls back to its previous numbers (150/150 -> 126/150 fails)",
      _rc != 0 and "down 16.0 points against the last build" in _out)
_rc, _out = _cov_run_b(135, {"metric": "own-page", "upcoming": 150, "with": 150, "baseline": {"plays": 100.0}})
check("…a 10-point drop (100 % -> 90 %, on the floor) is only a warning",
      _rc == 0 and "warning: 5c2" in _out and "down 10.0 points against the baseline" in _out)
_rc, _out = _cov_run_b(132, {"metric": "own-page", "upcoming": 150, "with": 150, "baseline": {"plays": 100.0}})
check("…a 12-point drop to 88 % fails: under the 90 % floor", _rc != 0 and "below the 90 % floor" in _out)
# A slow decline: 100 % -> 98 % -> 96 %, 2 points a run, the baseline kept by
# refresh_all.poster_baseline() between runs. Against the previous run alone it
# never drops 3 points; against the baseline the run that crosses 3 points warns.
_prev_b, _seen_b, _ok_b = {"metric": "own-page", "upcoming": 150, "with": 150}, [], True
_prev_b["baseline"] = _RF.poster_baseline({}, _prev_b, True)
for _n in (147, 144):
    _rc, _out = _cov_run_b(_n, _prev_b)
    _cur_b = _RF.poster_coverage_of(_out) or {}
    _pct_b = 100.0 * _n / 150
    _crossed = _prev_b["baseline"]["plays"] - _pct_b >= 3.0
    _warned = any("5c2" in w for w in _RF.gate_warnings_of(_out))
    _seen_b.append((_n, round(_prev_b["baseline"]["plays"], 2), _warned))
    _ok_b = _ok_b and _rc == 0 and _warned == _crossed and _cur_b.get("with") == _n
    _cur_b["baseline"] = _RF.poster_baseline(_prev_b, _cur_b, _rc == 0)
    _prev_b = _cur_b
check(f"a slow decline of 2 points a run warns on the run that is 3+ points under the baseline "
      f"(runs: {_seen_b})", _ok_b and [w for _, _, w in _seen_b] == [False, True])
check("…poster_baseline: rises with a better run, decays 0.5 a passed run, never on a failed one, "
      "and starts from an older report's numbers",
      _RF.poster_baseline({"metric": "own-page", "baseline": {"plays": 96.0}}, {"upcoming": 150, "with": 150}, True)
      == {"plays": 100.0}
      and _RF.poster_baseline({"metric": "own-page", "baseline": {"plays": 99.0}}, {"upcoming": 150, "with": 126}, True)
      == {"plays": 98.5}
      and _RF.poster_baseline({"metric": "own-page", "baseline": {"plays": 99.0}}, {"upcoming": 150, "with": 126}, False)
      == {"plays": 99.0}
      and _RF.poster_baseline({"metric": "own-page", "upcoming": 100, "with": 90}, {"upcoming": 100, "with": 85}, True)
      == {"plays": 89.5}
      and _RF.poster_baseline({"metric": None, "upcoming": 100, "with": 99}, {"upcoming": 100, "with": 85}, True)
      == {"plays": 85.0})
_vb_src = (ROOT / "scripts" / "verify_build.py").read_text(encoding="utf-8")
check("…refresh_all.POSTER_BASELINE_MIN equals verify_build's COVERAGE_MIN_SHOWS / COVERAGE_MIN_FILMS",
      f"COVERAGE_MIN_SHOWS = {_RF.POSTER_BASELINE_MIN['plays']}\n" in _vb_src
      and f"COVERAGE_MIN_FILMS = {_RF.POSTER_BASELINE_MIN['films']}\n" in _vb_src)
# Owner 2026-11-05: under the 95 % bar the refresh runs the poster diagnostic and fix
# pass (poster_fix.py) right after poster health; at or above it the step is skipped.
_pf_root = pathlib.Path(tempfile.mkdtemp(prefix="sgpf-"))
(_pf_root / "a.json").write_text(_json.dumps({"shows": {"with": 505, "upcoming": 532, "pct": 94.9},
                                              "films": {"with": 196, "upcoming": 204, "pct": 96.1}}), encoding="utf-8")
(_pf_root / "b.json").write_text(_json.dumps({"shows": {"with": 95, "upcoming": 100, "pct": 95.0},
                                              "films": {"with": 196, "upcoming": 204, "pct": 96.1}}), encoding="utf-8")
check("refresh_all.poster_fix_needed: plays at 94.9 % (505/532) run the poster fix pass, 95.0 % does not",
      _RF.poster_fix_needed(_pf_root / "a.json") is True and _RF.poster_fix_needed(_pf_root / "b.json") is False)
_rf_names = [s[1] for s in _RF.STEPS]
check("…the poster fix step comes right after poster health, before the share pages and the CSP",
      _rf_names.index("poster_fix.py") == _rf_names.index("poster_health.py") + 1
      and _rf_names.index("poster_fix.py") < _rf_names.index("gen_share_pages.py"))
_pf_saved, _pf_ran, _pf_dropped = (_RF.poster_fix_needed, _RF.run, _RF.drop_health_entries), [], []
try:
    _RF.drop_health_entries = lambda path, venue: _pf_dropped.append(venue)
    _RF.poster_fix_needed = lambda path=None: False
    _RF.run = lambda *a: _pf_ran.append(a[1]) or {"step": a[0], "script": a[1], "ok": True}
    _pf_res = _RF.run_steps([("poster health", "poster_health.py", []), ("poster fix", "poster_fix.py", [])])
    _RF.poster_fix_needed = lambda path=None: True
    _RF.run_steps([("poster fix", "poster_fix.py", [])])
finally:
    _RF.poster_fix_needed, _RF.run, _RF.drop_health_entries = _pf_saved
check("…run_steps skips poster_fix.py at or above the bar (recorded as skipped, ok, an earlier night's "
      "poster-fix note dropped from health.json) and runs it under",
      _pf_ran == ["poster_health.py", "poster_fix.py"] and _pf_res[1].get("skipped") and _pf_res[1]["ok"]
      and _pf_dropped == ["poster-fix"])
_hj_pf = _pf_root / "health.json"
_hj_pf.write_text(_json.dumps([{"level": "warning", "venue": "poster-fix", "message": "old"},
                               {"level": "error", "venue": "cineland", "message": "x"}]), encoding="utf-8")
_RF.drop_health_entries(_hj_pf, "poster-fix")
check("…drop_health_entries keeps the other venues' entries",
      [e["venue"] for e in _json.loads(_hj_pf.read_text(encoding="utf-8"))] == ["cineland"])

# ---------------------------------------------------------------------------
# 4c2a: BOXONLY — performances a theatre sells only at its box office
# ---------------------------------------------------------------------------
print("4c2a: BOXONLY")
_bo_fn = "function boxOnly(k,i,v,d,t){return null;}"


def _bo_page(entries_js, with_fn=True):
    """The minimal page with BOXONLY declared and, unless with_fn is False, the app's
    boxOnly() on a line of its own in the same script."""
    h = _minimal_html(extra_js=f"const BOXONLY={entries_js};")
    return h.replace("/* SOFIA-DATA-END */", f"{_bo_fn}\n/* SOFIA-DATA-END */", 1) if with_fn else h


_bo_ok = _json.dumps([["show0", _FUTURE, "10:00", None, "https://th0.example.bg/play/1"]])
_rc, _out = _run_out(_bo_page(_bo_ok))
check("a BOXONLY entry naming a real performance exits 0 (and is counted)",
      _rc == 0 and "BOXONLY: 1 performance(s)" in _out)
check("an empty BOXONLY exits 0 (no boxOnly() needed)",
      _run(_minimal_html(extra_js="const BOXONLY=[];"), skip_freshness=True) == 0)
_bo_lost = _json.dumps([["show0", _FUTURE, "23:59", None, None]])
_rc, _out = _run_out(_bo_page(_bo_lost))
check("a BOXONLY entry with no PERFORMANCES row exits non-zero",
      _rc != 0 and "name no PERFORMANCES row" in _out)
_bo_js = _json.dumps([["show0", _FUTURE, "10:00", "javascript:alert(1)", None]])
_rc, _out = _run_out(_bo_page(_bo_js))
check("a BOXONLY alt link that is not http(s) exits non-zero",
      _rc != 0 and "BOXONLY entr(ies) are not" in _out)
_bo_short = _json.dumps([["show0", _FUTURE, "10:00"]])
_rc, _out = _run_out(_bo_page(_bo_short))
check("a BOXONLY entry without its alt and page slots exits non-zero",
      _rc != 0 and "BOXONLY entr(ies) are not" in _out)
_bo_dup = _json.dumps([["show0", _FUTURE, "10:00", None, None]] * 2)
_rc, _out = _run_out(_bo_page(_bo_dup))
check("a duplicate BOXONLY entry exits non-zero", _rc != 0 and "duplicate BOXONLY" in _out)
_rc, _out = _run_out(_bo_page(_bo_ok, with_fn=False))
check("BOXONLY entries in an app without boxOnly() exit non-zero (they would offer Купи билет)",
      _rc != 0 and "no boxOnly()" in _out)

# ---------------------------------------------------------------------------
# 4c2a1: PLINKS, one performance's own purchase page
# ---------------------------------------------------------------------------
print("4c2a1: PLINKS")
_pl_fn = "function perfTixUrl(i,d,t){return '';}"
# show0's performances (see _bulk_performances): _FUTURE 10:00 and +5 days 10:00
_F5 = (datetime.date.today() + datetime.timedelta(days=6)).isoformat()


def _pl_page(entries, boxonly=None, with_fn=True):
    """The minimal page with PLINKS (and BOXONLY when given) declared and, unless with_fn is
    False, the app's perfTixUrl() and boxOnly() on lines of their own."""
    js = f"const PLINKS={_json.dumps(entries)};"
    if boxonly is not None:
        js += f"\n        const BOXONLY={_json.dumps(boxonly)};"     # the page's own indent (dedent)
    h = _minimal_html(extra_js=js)
    fns = (_pl_fn + "\n" + _bo_fn) if with_fn else _bo_fn
    return h.replace("/* SOFIA-DATA-END */", f"{fns}\n/* SOFIA-DATA-END */", 1)


_NT = "https://www.nationaltheatre.bg/bg/predstavlenie/medeya/"
_pl_ok = [["show0", _FUTURE, "10:00", _NT + _FUTURE + "|10:00:00"],
          ["show0", _F5, "10:00", "https://epaygo.bg/1438494211"]]
_rc, _out = _run_out(_pl_page(_pl_ok))
check("PLINKS naming their own performances exit 0 (and are counted)",
      _rc == 0 and "PLINKS: 2 performance(s)" in _out)
check("an empty PLINKS exits 0 (no perfTixUrl() needed)",
      _run(_minimal_html(extra_js="const PLINKS=[];"), skip_freshness=True) == 0)
_rc, _out = _run_out(_pl_page([["show0", _FUTURE, "10:00", _NT + _F5 + "|10:00:00"]]))
check("a PLINKS url that spells another date exits non-zero",
      _rc != 0 and "encode another date/time than their row" in _out)
_rc, _out = _run_out(_pl_page([["show0", _FUTURE, "10:00", _NT + _FUTURE + "|20:00:00"]]))
check("a PLINKS url that spells another time exits non-zero",
      _rc != 0 and "encode another date/time than their row" in _out)
_rc, _out = _run_out(_pl_page([["show0", _FUTURE, "10:00", _NT.rstrip("/") + "/" + _FUTURE + "%7C10%3A00%3A00"]]))
check("a PLINKS url with its own date and time %-encoded exits 0", _rc == 0)
_rc, _out = _run_out(_pl_page([["show0", _FUTURE, "23:59", "https://epaygo.bg/1"]]))
check("a PLINKS entry with no PERFORMANCES row exits non-zero",
      _rc != 0 and "PLINKS entr(ies) name no PERFORMANCES row" in _out)
_rc, _out = _run_out(_pl_page([["show0", _FUTURE, "10:00", "https://epaygo.bg/1"],
                               ["show0", _F5, "10:00", "https://epaygo.bg/1"]]))
check("one PLINKS url given to two performances exits non-zero",
      _rc != 0 and "given to more than one performance" in _out)
_rc, _out = _run_out(_pl_page([["show0", _FUTURE, "10:00", "https://epaygo.bg/1"]] * 2))
check("a duplicate PLINKS entry exits non-zero", _rc != 0 and "duplicate PLINKS" in _out)
_rc, _out = _run_out(_pl_page([["show0", _FUTURE, "10:00", "javascript:alert(1)"]]))
check("a PLINKS url that is not http(s) exits non-zero",
      _rc != 0 and "PLINKS entr(ies) are not" in _out)
_rc, _out = _run_out(_pl_page([["show0", _FUTURE, "10:00", "https://epaygo.bg/1"]],
                              boxonly=[["show0", _FUTURE, "10:00", None, None]]))
check("a box-office-only performance (BOXONLY) with a PLINKS link exits non-zero",
      _rc != 0 and "(BOXONLY) have a PLINKS buy link" in _out)
_rc, _out = _run_out(_pl_page(_pl_ok, with_fn=False))
check("PLINKS entries in an app without perfTixUrl() exit non-zero",
      _rc != 0 and "no perfTixUrl()" in _out)
_rc, _out = _run_out(_pl_page(_pl_ok).replace(
    "const LINKS=[];", 'const LINKS=[["show0","' + _NT + _FUTURE + '|10:00:00"]];', 1))
check("the neutral-LINKS check still fails a show link naming one performance",
      _rc != 0 and "5c LINKS" in _out)

# ---------------------------------------------------------------------------
# 4c2a2: FESTROWS — festival screenings at box-office-only cinemas (Одеон, G8)
# ---------------------------------------------------------------------------
print("4c2a2: FESTROWS")
_fr_fn = "function festSaleUrl(i,v,d,t){return '';}"
_C0 = '"cinema0": {"label": "CC0", "url": "https://example0.bg/"}'


def _fr_page(entries_js, with_fn=True, c0_url="https://example0.bg/"):
    """cinema0 sells its own programme only at its box office (BOOKING inPerson)."""
    h = _minimal_html(extra_js=f"const FESTROWS={entries_js};")
    assert _C0 in h
    h = h.replace(_C0, '"cinema0": {"label": "CC0", "url": "%s", "inPerson": true}' % c0_url, 1)
    return h.replace("/* SOFIA-DATA-END */", f"{_fr_fn}\n/* SOFIA-DATA-END */", 1) if with_fn else h


# an epaygo.bg link carries its page's own title (10th field, 2026-10-29), which names the row's film
_fr_ok = _json.dumps([["f0", "cinema0", _FUTURE, "10:00", "cinelibri", "https://epaygo.bg/1050441144", None, None, None,
                       "ФИЛМ 0"]])
_rc, _out = _run_out(_fr_page(_fr_ok))
check("a FESTROWS entry for a screening at a box-office cinema exits 0 (and is counted)",
      _rc == 0 and "FESTROWS: 1 festival" in _out)
_rc, _out = _run_out(_fr_page(_json.dumps([["f0", "cinema0", _FUTURE, "10:00", "cinelibri", None]])))
check("a FESTROWS entry without a link exits 0", _rc == 0)
_rc, _out = _run_out(_fr_page(_json.dumps([["f1", "cinema1", _FUTURE, "10:00", "cinelibri", None]])))
check("a FESTROWS entry at a cinema that sells online anyway exits non-zero",
      _rc != 0 and "sells online anyway" in _out)
_rc, _out = _run_out(_fr_page(_json.dumps([["f0", "cinema0", _FUTURE, "23:59", "cinelibri", None]])))
check("a FESTROWS entry with no SHOWTIMES row exits non-zero", _rc != 0 and "name no SHOWTIMES row" in _out)
_rc, _out = _run_out(_fr_page(_json.dumps([["f0", "cinema0", _FUTURE, "10:00", "cinelibri", "https://example0.bg/x"]])))
check("a FESTROWS link that is not a festival or ticket-shop page exits non-zero",
      _rc != 0 and "FESTROWS entr(ies) are not" in _out)
_rc, _out = _run_out(_fr_page(_fr_ok, with_fn=False))
check("FESTROWS entries in an app without festSaleUrl() exit non-zero", _rc != 0 and "no festSaleUrl()" in _out)
# the sale state (7th field, 2026-10-29): onsale / soldout / notyet / null
_fr7 = lambda st: _json.dumps([["f0", "cinema0", _FUTURE, "10:00", "cinelibri", "https://epaygo.bg/1050441144", st,
                                 None, None, "ФИЛМ 0"]])
_fr_fn_both = _fr_fn + "\nfunction festSaleState(i,v,d,t){return '';}"
_fr_fn0 = _fr_fn
_fr_fn = _fr_fn_both
for _st in ("soldout", "notyet", "onsale", None):
    _rc, _out = _run_out(_fr_page(_fr7(_st)))
    check(f"a FESTROWS entry with sale state {_st!r} exits 0", _rc == 0)
_rc, _out = _run_out(_fr_page(_fr7("soldout")))
check("a sold-out FESTROWS entry is counted", "1 sold out, 0 not on sale yet" in _out)
_rc, _out = _run_out(_fr_page(_fr7("maybe")))
check("a FESTROWS sale state outside onsale/soldout/notyet exits non-zero", _rc != 0 and "FESTROWS entr(ies) are not" in _out)
# the day the state was read (9th field, 2026-10-29): YYYY-MM-DD or null
_fr9 = lambda rd: _json.dumps([["f0", "cinema0", _FUTURE, "10:00", "cinelibri", "https://epaygo.bg/1050441144", "onsale",
                                None, rd, "ФИЛМ 0"]])
for _rd in ("2026-10-29", None):
    _rc, _out = _run_out(_fr_page(_fr9(_rd)))
    check(f"a FESTROWS entry read on {_rd!r} (9th field) exits 0", _rc == 0)
_rc, _out = _run_out(_fr_page(_fr9("yesterday")))
check("a FESTROWS read day that is not YYYY-MM-DD exits non-zero", _rc != 0 and "FESTROWS entr(ies) are not" in _out)
# the ticket seller's start time (11th field, owner 2026-10-29): shown, never the venue's
_fr11 = lambda shown, st: _json.dumps([["f0", "cinema0", _FUTURE, shown, "cinelibri", "https://epaygo.bg/1050441144",
                                        "onsale", None, None, "ФИЛМ 0", st]])
for _st in ("10:00", None):
    _rc, _out = _run_out(_fr_page(_fr11("10:00", _st)))
    check(f"a FESTROWS entry whose seller time is {_st!r} at its shown 10:00 exits 0", _rc == 0)
_rc, _out = _run_out(_fr_page(_fr11("10:00", "10:30")))
check("a FESTROWS entry showing the venue's 10:00 while the seller's verified time is 10:30 exits non-zero",
      _rc != 0 and "not the ticket seller's" in _out and "seller 10:30" in _out)
_rc, _out = _run_out(_fr_page(_fr11("10:00", "half past")))
check("a FESTROWS seller time that is not HH:MM exits non-zero", _rc != 0 and "FESTROWS entr(ies) are not" in _out)
_fr_fn = _fr_fn0
_rc, _out = _run_out(_fr_page(_fr7("notyet")))
check("a not-on-sale FESTROWS entry in an app without festSaleState() exits non-zero",
      _rc != 0 and "no festSaleState()" in _out)
_rc, _out = _run_out(_fr_page(_fr7("onsale")))
check("an on-sale FESTROWS entry needs no festSaleState()", _rc == 0)
_rc, _out = _run_out(_fr_page("[]", c0_url="https://example0.bg/#buy-tickets"))
check("a box-office cinema whose BOOKING url is a '#buy' ticket anchor exits non-zero",
      _rc != 0 and "sells only at its box office but its url is a ticket page" in _out)
_rc, _out = _run_out(_fr_page("[]", c0_url="https://epaygo.bg/123"))
check("a box-office cinema whose BOOKING url is a ticket seller's exits non-zero",
      _rc != 0 and "sells only at its box office but its url is a ticket page" in _out)

# ---------------------------------------------------------------------------
# 4c2a2: a festival cinema (BOOKING festival: Кино Euro Cinema, owner 2026-10-29) and the
# epaygo place (FESTROWS 8th field): no row under G8 whose epaygo page names Euro Cinema
# ---------------------------------------------------------------------------
print("4c2a2: festival cinema + epaygo place")
_EC_FIELDS = ', "area": "бул. „Александър Стамболийски“ 17", "areaEn": "17 Aleksandar Stamboliyski Blvd.", ' \
             '"maps": "https://www.google.com/maps/search/?api=1&query=42.696825%2C23.319943"'
_EP = "https://epaygo.bg/1354611053"
_PL_EC, _PL_G8 = 'Кино "Euro Cinema"', "Културен център G8"


def _ec_page(entries, vlinks=None, ec_fields=_EC_FIELDS):
    """cinema0 -> g8 (box office only), cinema1 -> euro-cinema (BOOKING festival)."""
    _fn = "function festSaleUrl(i,v,d,t){return '';}\nfunction festSaleState(i,v,d,t){return '';}"
    h = _minimal_html(extra_js="const FESTROWS=" + _json.dumps(entries) + ";",
                      vlinks_override=_json.dumps(vlinks) if vlinks else "")
    h = h.replace(_C0, '"cinema0": {"label": "CC0", "url": "https://example0.bg/", "inPerson": true}', 1)
    h = h.replace('"cinema1": {"label": "CC1", "url": "https://example1.bg/"}',
                  '"cinema1": {"label": "CC1", "url": "https://www.cinelibri.com/eurocinema/", "festival": true}', 1)
    h = h.replace('{"id": "cinema1", "chain": "CC", "name": "Cinema 1", "city": "Sofia"}',
                  '{"id": "cinema1", "chain": "CC", "name": "Cinema 1", "city": "Sofia"' + ec_fields + '}', 1)
    h = h.replace('"cinema0"', '"g8"').replace('"cinema1"', '"euro-cinema"')
    return h.replace("/* SOFIA-DATA-END */", _fn + "\n/* SOFIA-DATA-END */", 1)


_ec_ok = [["f1", "euro-cinema", _FUTURE, "10:00", "cinelibri", _EP, "onsale", _PL_EC, None, "Филм 1"],
          ["f0", "g8", _FUTURE, "10:00", "cinelibri", "https://epaygo.bg/2355774239", "onsale", _PL_G8, None, "Филм 0"]]
_rc, _out = _run_out(_ec_page(_ec_ok))
check("FESTROWS at a festival cinema (Euro Cinema) and at G8, each where epaygo places it, exit 0",
      _rc == 0 and "FESTROWS: 2 festival" in _out)
_rc, _out = _run_out(_ec_page([["f1", "euro-cinema", _FUTURE, "10:00", "cinelibri", _EP, None, None, None, "Филм 1"]]))
check("…a row whose epaygo place is not known (null) exits 0", _rc == 0)
_rc, _out = _run_out(_ec_page([["f0", "g8", _FUTURE, "10:00", "cinelibri", _EP, "onsale", _PL_EC, None, "Филм 0"]]))
check("a FESTROWS row under G8 whose epaygo page names Euro Cinema exits non-zero",
      _rc != 0 and "filed under a cinema their epaygo.bg page does not name" in _out)
_rc, _out = _run_out(_ec_page([["f1", "euro-cinema", _FUTURE, "10:00", "cinelibri", _EP, "onsale", _PL_G8, None, "Филм 1"]]))
check("…and vice versa (under Euro Cinema, epaygo names G8)",
      _rc != 0 and "filed under a cinema their epaygo.bg page does not name" in _out)
_rc, _out = _run_out(_ec_page(_ec_ok, vlinks=[["f0", "g8", _EP]]))
check("a G8 VLINKS entry linking an epaygo event stored as Euro Cinema's exits non-zero",
      _rc != 0 and "VLINKS entr(ies) link an epaygo.bg event at another cinema" in _out)
_rc, _out = _run_out(_ec_page([["f1", "euro-cinema", _FUTURE, "10:00", "cinelibri", _EP, "onsale", 5]]))
check("a FESTROWS place that is not a string or null exits non-zero", _rc != 0 and "FESTROWS entr(ies) are not" in _out)
# the epaygo title (10th field, skeptic 2026-10-29): CineLibri's 4 Nov 19:45 pair — Отечество at Euro
# Cinema (epaygo 1708861677), Черното топче at G8 (4036081133) — two films at one hour, told apart
# by the title each epaygo page names (fixtures festival_epaygo_1708861677 / _4036081133)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import scrape_programs as _SP  # noqa: E402
_FX = pathlib.Path(__file__).resolve().parent / "fixtures"
_T_OT = _SP.parse_epaygo_title((_FX / "festival_epaygo_1708861677.html").read_text(encoding="utf-8"))
_T_CT = _SP.parse_epaygo_title((_FX / "festival_epaygo_4036081133.html").read_text(encoding="utf-8"))
_EP_OT, _EP_CT = "https://epaygo.bg/1708861677", "https://epaygo.bg/4036081133"


def _pair_page(entries, vlinks=None):
    """f0 = Черното топче (catalogue 'Синелибри: Черното топче'), f1 = Отечество; both at 10:00."""
    h = _ec_page(entries, vlinks)
    for k, a, b in (("bg", "Филм 0", "Синелибри: Черното топче"), ("en", "Film 0", "La bola negra"),
                    ("bg", "Филм 1", "Отечество"), ("en", "Film 1", "Fatherland")):
        a, b = f'"{k}": {_json.dumps(a)}', f'"{k}": {_json.dumps(b)}'
        assert a in h, a
        h = h.replace(a, b, 1)
    return h


_pair_ok = [["f1", "euro-cinema", _FUTURE, "10:00", "cinelibri", _EP_OT, "onsale", _PL_EC, None, _T_OT],
            ["f0", "g8", _FUTURE, "10:00", "cinelibri", _EP_CT, "onsale", "Културен център G8 зала 1", None, _T_CT]]
check("fixtures: the two 4 Nov 19:45 epaygo pages name ОТЕЧЕСТВО and ЧЕРНОТО ТОПЧЕ",
      (_T_OT, _T_CT) == ("ОТЕЧЕСТВО", "ЧЕРНОТО ТОПЧЕ"))
_rc, _out = _run_out(_pair_page(_pair_ok, vlinks=[["f1", "euro-cinema", _EP_OT], ["f0", "g8", "https://www.cinelibri.com/chernoto-topche/"]]))
check("the 4 Nov 19:45 pair, each film with its own epaygo page (title stored), exits 0", _rc == 0 and "FESTROWS: 2 festival" in _out)
_rc, _out = _run_out(_pair_page([["f0", "euro-cinema", _FUTURE, "10:00", "cinelibri", _EP_OT, "onsale", _PL_EC, None, _T_OT]]))
check("the crossed pair: Черното топче under Euro Cinema with Отечество's epaygo page exits non-zero",
      _rc != 0 and "link an epaygo.bg event that sells another film" in _out)
_rc, _out = _run_out(_pair_page([["f1", "g8", _FUTURE, "10:00", "cinelibri", _EP_CT, "onsale", "Културен център G8 зала 1",
                                  None, _T_CT]]))
check("…and Отечество under G8 with Черното топче's page exits non-zero",
      _rc != 0 and "link an epaygo.bg event that sells another film" in _out)
_rc, _out = _run_out(_pair_page([["f1", "euro-cinema", _FUTURE, "10:00", "cinelibri", _EP_OT, "onsale", _PL_EC]]))
check("an epaygo link without its stored title (never checked against the film) exits non-zero",
      _rc != 0 and "without its stored title" in _out)
_rc, _out = _run_out(_pair_page([["f1", "euro-cinema", _FUTURE, "10:00", "cinelibri", None, None, None, None, None]]))
check("a FESTROWS row without a link needs no title", _rc == 0)
_rc, _out = _run_out(_pair_page(_pair_ok, vlinks=[["f0", "euro-cinema", _EP_OT]]))
check("a VLINKS entry linking an epaygo event FESTROWS stores for another film exits non-zero",
      _rc != 0 and "VLINKS entr(ies) link an epaygo.bg event FESTROWS stores for another film" in _out)
_rc, _out = _run_out(_pair_page([["f1", "euro-cinema", _FUTURE, "10:00", "cinelibri", _EP_OT, "onsale", _PL_EC, None, 7]]))
check("a FESTROWS epaygo title that is not a string or null exits non-zero", _rc != 0 and "FESTROWS entr(ies) are not" in _out)

_rc, _out = _run_out(_ec_page([], ec_fields=', "area": "бул. „Александър Стамболийски“ 17", "areaEn": "17 Aleksandar Stamboliyski Blvd."'))
check("a festival cinema without a map place exits non-zero", _rc != 0 and "has no map place" in _out)
_rc, _out = _run_out(_ec_page([], ec_fields=', "maps": "https://www.google.com/maps/search/?api=1&query=42.69%2C23.31"'))
check("a festival cinema without an address exits non-zero", _rc != 0 and "has no address" in _out)

# ---------------------------------------------------------------------------
# 5c4: ratings coverage (owner, 2026-11-04: "Оценки от IMDb" at 47.1 %)
# ---------------------------------------------------------------------------
print("5c4: ratings coverage (films with a genuine score)")
sys.path.insert(0, str(ROOT / "scripts"))
import re as _re_rc
import ratings_coverage as _RC
_src_rc = (ROOT / "src" / "sofia-screen.artifact.html").read_text(encoding="utf-8")
_m_rc = _re_rc.search(r"const TMDB_SHOW_MIN=(\d+);", _src_rc)
check("the page's TMDB_SHOW_MIN equals ratings_coverage.TMDB_SHOW_MIN (the coverage counts what the page shows)",
      bool(_m_rc) and int(_m_rc.group(1)) == _RC.TMDB_SHOW_MIN)
_m_rci = _re_rc.search(r"const IMDB_SHOW_MIN=(\d+);", _src_rc)
check("the page's IMDB_SHOW_MIN equals ratings_coverage.IMDB_SHOW_MIN (an IMDb rating from fewer votes is neither shown nor counted)",
      bool(_m_rci) and int(_m_rci.group(1)) == _RC.IMDB_SHOW_MIN)
check("imdb_votes reads the dataset's counts (7, 950, 12,500, 1.2K, 2.0M; unknown is None)",
      [_RC.imdb_votes(v) for v in ("7", "950", "12,500", "1.2K", "2.0M", "", None, "N/A")]
      == [7, 950, 12500, 1200, 2000000, None, None, None])
check("scores: IMDb from 7, 10 or 99 votes is not a score; from 100 it is; with no vote count (curated seed) it is",
      [("imdb" in _RC.scores(f, a)) for f, a in (({}, {"imdb": 8.5, "imdbVotes": "7"}),
                                                  ({}, {"imdb": 3.6, "imdbVotes": "10"}),
                                                  ({}, {"imdb": 7.0, "imdbVotes": "99"}),
                                                  ({}, {"imdb": 7.0, "imdbVotes": "100"}),
                                                  ({"imdb": 7.2}, {}))] == [False, False, False, True, True])
for _k in ("IMDB_STALE_BELOW", "IMDB_STALE_TMDB_MIN", "IMDB_STALE_GAP"):
    _m_st = _re_rc.search(r"\b%s=([\d.]+)" % _k, _src_rc)
    check(f"the page's {_k} equals ratings_coverage.{_k}",
          bool(_m_st) and float(_m_st.group(1)) == float(getattr(_RC, _k)))
check("scores: Историите на нощта's shape (IMDb 3.6 from 10 votes, TMDB 6.3 from 22) shows TMDB only",
      _RC.scores({}, {"imdb": 3.6, "imdbVotes": "10", "tv": 6.3, "tc": 22}) == {"tmdb": 6.3})
check("imdb_shown: under 1000 votes, 2.0 or more from TMDB (from 20 votes) is stale and hidden; 1.9 away, "
      "TMDB from 19 votes or IMDb from 1000 votes is kept",
      [_RC.imdb_shown({}, a) for a in ({"imdb": 8.5, "imdbVotes": "500", "tv": 6.3, "tc": 22},
                                       {"imdb": 7.1, "imdbVotes": "999", "tv": 5.1, "tc": 20},
                                       {"imdb": 8.2, "imdbVotes": "500", "tv": 6.3, "tc": 22},
                                       {"imdb": 8.5, "imdbVotes": "500", "tv": 6.3, "tc": 19},
                                       {"imdb": 8.5, "imdbVotes": "1.0K", "tv": 6.3, "tc": 22})]
      == [None, None, 8.2, 8.5, 8.5])
for _t, _g, _want in (("Rammstein - Live in Mexico City", [], "live"),
                      ("GEORGE MICHAEL: THE FAITH TOUR", [], "live"),
                      ("Stray Kids World Tour <RUN IT> LIVE VIEWING", ["Музикален"], "live"),
                      ("КОЛЕДЕН КОНЦЕРТ НА АНДРЕ РИЙО 2026", [], "live"),
                      ("Royal Ballet: Манон", [], "live"),
                      ("CS2: PGL Major Singapore ФИНАЛ | На живо", ["Спорт"], "live"),
                      ("League of Legends Worlds 26 | Finals", ["Спорт"], "live"),
                      ("Церемония по награждаване на символите на Софийските квартали", [], "event"),
                      ("Майсторския клас на проф. Георги Дюлгеров", [], "event"),
                      ("Secret Screening", ["Екшън"], "event"),
                      ("„СОФИЙСКИТЕ КВАРТАЛИ” И ПРОЖЕКЦИЯ НА “НАШИЯТ КВАРТАЛ”", [], "event"),
                      ("Внимавай какво си пожелаваш - къси филми (блок 3)", [], "shorts"),
                      ("Късометражен конкурс", [], "shorts"),
                      ("Безсмъртният и красавицата 2: Еликсир на живота", ["Анимация"], "film"),
                      ("Оста на живота", ["Драма"], "film"),
                      ("Нирванна - Бандата. Шоуто. Филмът.", [], "film"),
                      ("Шведското торпедо", ["Биографичен", "Спорт"], "film"),
                      ("Финалът", ["Драма"], "film"),
                      ("Синьото е топъл цвят", [], "film"),
                      ("It’s Alive! Хорър Филм Фест Част IV: LIVE ЕКШЪН ДУБЛАЖ - Жени кечистки срещу ацтешката мумия - с Драго Симеонов и Самуил Петканов", ["Екшън"], "film"),
                      ("Носферату - live score", [], "film"),
                      ("Метрополис с музикален съпровод на живо", [], "film"),
                      ("Rammstein - Live in Mexico City (live dubbing night)", [], "live"),
                      ("Концерт с LIVE дублаж", [], "live")):
    check(f"classify({_t!r}) is {_want}", _RC.classify({"bg": _t, "genres": _g})[0] == _want)
_d = "2026-11-04"
_films_rc = [{"id": "a", "bg": "А", "genres": [], "imdb": 7.0},
             {"id": "b", "bg": "Б", "genres": []},
             {"id": "b2", "bg": "Б 2", "genres": []},
             {"id": "c", "bg": "В", "genres": []},
             {"id": "d", "bg": "Г", "genres": []},
             {"id": "e", "bg": "Rammstein - Live", "genres": []},
             {"id": "old", "bg": "Стар", "genres": [], "imdb": 8.0}]
_st_rc = [[i, "v", "2026-11-05", ["10:00"]] for i in ("a", "b", "b2", "c", "d", "e")] + [["old", "v", "2026-11-01", ["10:00"]]]
_art_rc = {"b": {"tv": 6.4, "tc": 32}, "b2": {"tv": 6.4, "tc": 32}, "c": {"tv": 9.0, "tc": 1, "rt": 96},
           "d": {"tv": 5.0, "tc": 4}}
_side_rc = {"b": {"matched": True, "tmdb_id": 9}, "b2": {"matched": True, "tmdb_id": 9},
            "c": {"matched": True, "tmdb_id": 3, "imdb_id": "tt3"}, "d": {"matched": True, "tmdb_id": 4, "vote_count": 4}}
_r = _RC.ratings_coverage(_films_rc, _st_rc, _art_rc, _d, _side_rc)
check("coverage: only films with a screening from today; a concert is counted apart; one film's two records once",
      (_r["titles"], _r["films"], _r["records"], _r["non_films"]["live"]) == (6, 4, 5, ["e"]))
check("coverage: per source as the page shows it (TMDB from 10 votes only; a 1-vote 9.0 is not a score)",
      {k: v["with"] for k, v in _r["per_source"].items()} == {"imdb": 1, "tmdb": 1, "rt": 1, "mc": 0})
check("coverage: any score 3 of 4 films (75 %); ratable counts the 4-vote film, so 3 of 4 there too",
      (_r["any"]["with"], _r["any"]["pct"], _r["ratable"]["films"]) == (3, 75.0, 4))
check("coverage: the film without a score is listed with the reason",
      [(w["id"], "below 10" in w["why"]) for w in _r["without"]] == [("d", True)])
_prev_rc = {"metric": _r["metric"], "scored": {"a": ["i", None], "b": ["t", 9], "c": ["r", 3]}}
_cur_rc = {"scored": {"a": ["", None], "b": ["", 9], "c": ["", 99]}}
check("lost_scores: a film matched to the same TMDB film that lost a score is counted; a rematched one is not",
      _RC.lost_scores(_prev_rc, _cur_rc, min_films=1) == {"imdb": ["a"], "tmdb": ["b"]})
check("lost_scores: below the minimum of films nothing is blamed", _RC.lost_scores(_prev_rc, _cur_rc) == {})
check("lost_scores: IMDb ratings hidden by a change of the display rules are not a broken fetch; TMDB still compared",
      _RC.lost_scores(dict(_prev_rc, rules="imdb>=10"), dict(_cur_rc, rules=_RC.RULES), min_films=1) == {"tmdb": ["b"]})
# the gate: 5c4 never fails (warn, never block publishing); a loss is a WARNING
_art5 = {f"f{i}": {"imdb": 7.0 + i / 10} for i in range(3)}
_rc, _out = _run_out(_tr_page(_art5))
check("the gate prints RATINGS_COVERAGE and notes 3/20 films (15 %), without failing on coverage",
      _rc == 0 and "RATINGS_COVERAGE " in _out and "5c4 ratings: 3/20 films" in _out)
_rep_dir = pathlib.Path(tempfile.mkdtemp(prefix="sg5c4-"))
_rcl = [l for l in _out.splitlines() if l.startswith("RATINGS_COVERAGE ")]
_prev_rep = {"ratings_coverage": _json.loads(_rcl[-1].split(" ", 1)[1])} if _rcl else {}
(_rep_dir / "build_report.json").write_text(_json.dumps(_prev_rep), encoding="utf-8")
_env5 = {"SOFIA_PREV_REPORT": str(_rep_dir / "build_report.json")}
_rc, _out = _run_out(_tr_page(_art5), _env5)
check("…the same scores as the last build pass", _rc == 0)
_rc, _out = _run_out(_tr_page({}), _env5)
check("…three films that lost their IMDb rating since the last build (same match) are a 5c4 WARNING, not a failure",
      _rc == 0 and "5c4 ratings WARNING: 3 film(s) lost their imdb score" in _out)
check("…and that WARNING goes out as a \"  warning:\" line (refresh_all copies those into health.json "
      "and gate_warnings), not as a note",
      "  warning: 5c4 ratings WARNING: 3 film(s)" in _out and "  note: 5c4 ratings WARNING" not in _out)
sys.path.insert(0, str(ROOT / "scripts"))
from refresh_all import gate_warnings_of as _gw_of    # noqa: E402
check("…refresh_all.gate_warnings_of picks the 5c4 WARNING up",
      any(w.startswith("5c4 ratings WARNING: 3 film(s)") for w in _gw_of(_out)))

_rc, _out = _run_out(_tr_page({"f0": {"imdb": 7.0}, "f1": {"imdb": 7.1}}), _env5)
check("…one lost rating is no warning (RT can leave OMDb)", _rc == 0 and "5c4 ratings WARNING" not in _out)

# ---------------------------------------------------------------------------
# 5c5: no frozen scores in any sheet-rendered text (box, why, note, facts, synopses; BG/EN)
# ---------------------------------------------------------------------------
print("5c5: sheet-rendered texts carry no rating numbers")


def _bx_page(fe, films=None, shows=None, show_extra=None):
    """The minimal page with FILM_EXTRA set and the given FILMS / SHOWS rows (matched by
    id, so the bulk rows the other checks count stay) and SHOW_EXTRA entries merged in."""
    h = _minimal_html().replace("const FILM_EXTRA={};", "const FILM_EXTRA=" + _json.dumps(fe, ensure_ascii=False)
                                + ";", 1)
    for _cn, _cv in (("FILMS", films), ("SHOWS", shows), ("SHOW_EXTRA", show_extra)):
        if _cv is None:
            continue
        _m = re.search(r"^const %s=(.*);$" % _cn, h, flags=re.M)
        assert _m, _cn + " is not declared on one line in the minimal page"
        _cur = _json.loads(_m.group(1))
        if isinstance(_cur, list):
            _by = {r.get("id"): r for r in _cur}
            for _row in _cv:
                if _row["id"] in _by:
                    _by[_row["id"]].update(_row)
                else:
                    _cur.append(dict(_row))
        else:
            _cur.update(_cv)
        _line = "const %s=%s;" % (_cn, _json.dumps(_cur, ensure_ascii=False))
        h = h[:_m.start()] + _line + h[_m.end():]
    return h


_bx_ok = {"f0": {"box": "Бюджет 110 млн. $ · приходи 37,4 млн. $", "boxEn": "Budget $110 m · revenue $37.4 m"},
          "f1": {"box": "„Златна палма“, Кан 2025", "boxEn": "Palme d'Or, Cannes 2025",
                 "facts": ["Заснет на Super 16 mm лента", "„Оскар“ за чуждоезичен филм, 2021"]},
          "f2": {"box": "Рекорден старт; най-бързо влизане в IMDb Top 250",
                 "boxEn": "Record opening; fastest entry into IMDb Top 250",
                 "why": "Един от най-високо оценените филми на режисьора.",
                 "whyEn": "Critics were harsh, audiences loved it."},
          "f3": {"box": "Каса далеч над критическия прием", "boxEn": "20 years since the premiere",
                 "facts": ["Най-слабо приетият му филм от години"],
                 "factsEn": ["One of the year's sharpest splits between critics and audiences"]},
          "f4": {"box": "Премиера в Сънданс 2026", "fmt": "IMAX 70 mm · 2D", "fmtEn": "4K restoration, 35 mm print"},
          "f5": {"box": "„Оскар“ за чуждоезичен филм, 2021 · излиза на 1/10/2021",
                 "boxEn": "Opening weekend $12.5 m in 3,200 cinemas; 100% sold out in Sofia"}}
_ok_films = [{"id": "f0", "note": "„Златен лъв“ във Венеция 2025. Критиката го приема много по-добре от публиката.",
              "noteEn": "BAFTA for Best Film Not in the English Language. 7 Oscar nominations.",
              "synBg": "Седемгодишно момиче чака 3 часа донорски орган.", "synEn": "Season 2 of 5, episodes 1-3."}]
_rc, _out = _run_out(_bx_page(_bx_ok, films=_ok_films))
check("box-office takings, awards, festivals, records, an IMDb Top 250 entry and score-free notes pass",
      _rc == 0 and "5c5" not in _out)
if _rc != 0:
    print("      " + "\n      ".join(_out.strip().splitlines()[-4:]))
_BAD = "5c5 sheet text carries 1 frozen score"
for _name, _bad in (("critics/audience percentages in BG box fail", {"box": "58% критика, 69% публика"}),
                    ("an audience score in EN box fails", {"box": "Кан 2025", "boxEn": "98% audience score"}),
                    ("a critics score written after the word fails", {"box": "Кан 2025", "facts": ["90% при критиката"]}),
                    ("the reverse order (критиката 90%) fails", {"why": "Посрещнат от критиката 90% положително"}),
                    ("a bracketed score after the word fails", {"whyEn": "Critics were harsh (39%), fine."}),
                    ("'x% fresh' fails", {"factsEn": ["It is 87% fresh"]}),
                    ("an RT score fails", {"boxEn": "RT 57 %"}),
                    ("Rotten Tomatoes with a percentage fails", {"boxEn": "Rotten Tomatoes 91%"}),
                    ("an IMDb number fails", {"box": "IMDb 7.1 · Кан 2025"}),
                    ("'IMDb: 7' fails", {"factsEn": ["IMDb: 7"]}),
                    ("a Metacritic number written before the name fails", {"box": "Кан 2025 · 67 Metacritic"}),
                    ("'8.4 в IMDb' fails", {"facts": ["Метрикс: 8.4 в IMDb от 491 700 гласа"]}),
                    ("'98 on Metacritic' fails", {"factsEn": ["98 on Metacritic"]}),
                    ("'7,1 at TMDB' fails", {"factsEn": ["7,1 at TMDB"]}),
                    ("'91 in Rotten Tomatoes' fails", {"whyEn": "91 in Rotten Tomatoes"}),
                    ("a TMDB number fails", {"boxEn": "TMDB: 7.4"}),
                    ("a MyAnimeList score fails", {"box": "MyAnimeList 7.2 от 46 100 гласа"}),
                    ("a Tomatometer number fails", {"factsEn": ["Tomatometer: 94"]}),
                    ("a Popcornmeter number fails", {"factsEn": ["92% Popcornmeter"]}),
                    ("a CinemaScore grade fails", {"whyEn": "Audiences gave it a CinemaScore: A-"}),
                    ("a CinemaScore with a number fails", {"factsEn": ["CinemaScore 4"]}),
                    ("an x/10 score fails", {"boxEn": "8.5/10 from critics"}),
                    ("an 'x / 5' score fails", {"facts": ["Средно 4,5 / 5"]}),
                    ("an ambiguous '10/10 номинации' fails (reword it)", {"facts": ["10/10 номинации"]}),
                    ("'оценка 8' fails", {"why": "Средна оценка 8 от зрителите"}),
                    ("'rating: 7.5' fails", {"whyEn": "Overall rating: 7.5"}),
                    ("a score in fmt fails", {"fmtEn": "2D · IMDb 7.0"})):
    _rc, _out = _run_out(_bx_page({"f0": {"age": "12+"}, "f1": _bad}))
    check(_name, _rc != 0 and _BAD in _out and "FILM_EXTRA.f1." in _out)
for _name, _page, _where in (
        ("a score in a FILMS note fails",
         _bx_page({}, films=[{"id": "f1", "note": "BAFTA. 96% при критиката."}]), "FILMS.f1.note"),
        ("a score in a FILMS noteEn fails",
         _bx_page({}, films=[{"id": "f1", "noteEn": "98% from critics and 98 on Metacritic."}]), "FILMS.f1.noteEn"),
        ("a score in a FILMS synopsis fails",
         _bx_page({}, films=[{"id": "f1", "synEn": "A cult hit (IMDb 8.1) returns."}]), "FILMS.f1.synEn"),
        ("a score in a theatre review quote fails",
         _bx_page({}, shows=[{"id": "s1", "reviews": [{"src": "X", "text": "Оценка: 5/5"}]}]), "SHOWS.s1.reviews"),
        ("a score in SHOW_EXTRA facts fails",
         _bx_page({}, show_extra={"s1": {"factsEn": ["Rated 9/10 by critics"]}}), "SHOW_EXTRA.s1.factsEn")):
    _rc, _out = _run_out(_page)
    check(_name, _rc != 0 and _BAD in _out and _where in _out)
# edge fixes 2026-11-06: rating words beside a number, stars, the TMDB BG overview (ovBg)
for _name, _bad in (("'IMDb рейтинг 8,1' fails", {"facts": ["IMDb рейтинг 8,1"]}),
                    ("'рейтинг 8,1' fails", {"why": "Висок рейтинг 8,1 сред зрителите"}),
                    ("'оценка от 7.9' fails", {"facts": ["Средна оценка от 7.9"]}),
                    ("'Metacritic score: 81' fails", {"factsEn": ["Metacritic score: 81"]}),
                    ("'rated 8.4 by viewers' fails", {"whyEn": "A thriller rated 8.4 by viewers"}),
                    ("'4,5 звезди' fails", {"box": "4,5 звезди от критиката"})):
    _rc, _out = _run_out(_bx_page({"f0": {"age": "12+"}, "f1": _bad}))
    check("edge 5c5: " + _name, _rc != 0 and _BAD in _out and "FILM_EXTRA.f1." in _out)
_edge_ok = {"f0": {"box": "Рекорд: IMDb Top 250", "facts": ["10 номинации за Оскар", "Кан 2025"]},
            "f1": {"box": "Спечели 96 млн. долара", "boxEn": "Приходи $1.2 млрд", "whyEn": "Rated R for violence"}}
_rc, _out = _run_out(_bx_page(_edge_ok))
check("edge 5c5: award / box-office texts (IMDb Top 250, 10 номинации за Оскар, 96 млн. долара, $1.2 млрд, "
      "Кан 2025) still pass", _rc == 0 and "5c5" not in _out)


def _art_page(art):
    return _minimal_html().replace("const FILMINFO={};", "const FILMINFO={};\nconst TMDBART=" + _json.dumps(
        art, ensure_ascii=False) + ";", 1)


_rc, _out = _run_out(_art_page({"f1": {"ovBg": "Филмът има 8.4 в IMDb.", "ov": "A film."}}))
check("edge 5c5: a score in TMDBART ovBg (the BG sheet's fallback synopsis) fails",
      _rc != 0 and _BAD in _out and "TMDBART.f1.ovBg" in _out)
_rc, _out = _run_out(_art_page({"f1": {"ovBg": "Драма за едно семейство.", "ov": "A family drama."}}))
check("edge 5c5: a score-free TMDBART ovBg passes", _rc == 0 and "5c5" not in _out)
_rc, _out = _run_out(_minimal_html().replace("const FILM_EXTRA={};", "const FILM_EXTRA={\"f0\":{\"box\":1,};", 1))
check("an unparseable FILM_EXTRA fails (its sheet texts would go unchecked)",
      _rc != 0 and "5c5 FILM_EXTRA is declared but is not one parseable JSON line" in _out)

# ---------------------------------------------------------------------------
# Опера и балет, data track: the sale column of an opera row (DESIGN_SPEC §2.1.5)
# and PRELIM_FROM naming the opera (OPERA_ARCHITECTURE.md §4.4).
# ---------------------------------------------------------------------------
print("\nOpera data: the 6th PERFORMANCES column, PRELIM_FROM")
import re as _re_op                                                     # noqa: E402


def _opera_data_page(extra_perfs, prelim=None):
    """The minimal page plus the opera venue (kind "opera", unless the bulk venues
    already have one), one opera show and `extra_perfs`; prelim: PRELIM_FROM, else {}."""
    page = _minimal_html(performances_override=_json.dumps(_json.loads(_bulk_performances()) + extra_perfs,
                                                           ensure_ascii=False))
    m = _re_op.search(r"const THEATRES=(\[.*?\]);", page)
    ths = _json.loads(m.group(1))
    if not any(t.get("kind") == "opera" for t in ths):
        ths.append({"id": "opera", "name": "Софийска опера и балет", "nameEn": "Sofia Opera and Ballet",
                    "kind": "opera"})
    opera_id = next(t["id"] for t in ths if t.get("kind") == "opera")
    m2 = _re_op.search(r"const SHOWS=(\[.*?\]);", page)
    shows = _json.loads(m2.group(1)) + [{"id": "lebedovo-ezero", "title": "Лебедово езеро",
                                         "titleEn": "Swan Lake", "theatre": opera_id}]
    page = (page.replace(m.group(0), "const THEATRES=" + _json.dumps(ths, ensure_ascii=False) + ";", 1)
                .replace(m2.group(0), "const SHOWS=" + _json.dumps(shows, ensure_ascii=False) + ";", 1))
    if prelim is not None:
        page = page.replace("const PRELIM_FROM={};", "const PRELIM_FROM=" + _json.dumps(prelim) + ";", 1)
    return page, opera_id


_ROW_MSG = "PERFORMANCES row(s) are not [showId, date, time, hall, price]"
_op_day = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
for _st in ("soldout", "notyet"):
    _rc, _out = _run_out(_opera_data_page([["lebedovo-ezero", _op_day, "19:00", "Голяма зрителна зала", None, _st]])[0])
    check(f"opera data: an opera row with the sale state {_st!r} as a 6th column passes", _rc == 0 and _ROW_MSG not in _out)
_rc, _out = _run_out(_opera_data_page([["lebedovo-ezero", _op_day, "19:00", "Голяма зрителна зала", None, "cancelled"]])[0])
check("opera data: any other 6th value fails", _rc != 0 and _ROW_MSG in _out)
_rc, _out = _run_out(_opera_data_page([["show0", _op_day, "23:00", "Основна сцена", "", "soldout"]])[0])
check("opera data: a 6th column on a row of a theatre that is not the opera fails", _rc != 0 and _ROW_MSG in _out)
_far = (datetime.date.today() + datetime.timedelta(days=365)).isoformat()
_prelim_th = {f"th{i}": _far for i in range(6)}
_pg, _oid = _opera_data_page([["lebedovo-ezero", _op_day, "19:00", "Голяма зрителна зала", None]], prelim=_prelim_th)
_rc, _out = _run_out(_pg)
check("opera data: an opera show with performances but no PRELIM_FROM entry fails, naming the opera",
      _rc != 0 and "theatres with performances but no PRELIM_FROM entry" in _out and _oid in _out)
_rc, _out = _run_out(_opera_data_page([["lebedovo-ezero", _op_day, "19:00", "Голяма зрителна зала", None]],
                                      prelim=dict(_prelim_th, **{_oid: _far}))[0])
check("opera data: ...and passes once PRELIM_FROM names it", _rc == 0 and "no PRELIM_FROM entry" not in _out)

# ---------------------------------------------------------------------------
# Опера и балет (OPERA_ARCHITECTURE.md §9): the opera venue, the empty-surface
# health warning, and the third home copy /home/opera/.
# ---------------------------------------------------------------------------
print("\nOpera: THEATRES kind opera, OPERA_ON with no performances, home/opera/")
_OPERA_MSG = 'THEATRES must have exactly one venue with kind "opera"'
_rc, _out = _run_out(_minimal_html())
check("opera: THEATRES with exactly one kind:\"opera\" venue passes", _rc == 0 and _OPERA_MSG not in _out)
_rc, _out = _run_out(_minimal_html().replace(f"const THEATRES={_bulk_theatres()};",
                                             f"const THEATRES={_bulk_theatres(opera=0)};", 1))
check("opera: THEATRES without a kind:\"opera\" venue fails (the toggle would be empty)",
      _rc != 0 and _OPERA_MSG in _out and "found 0" in _out)
_rc, _out = _run_out(_minimal_html().replace(f"const THEATRES={_bulk_theatres()};",
                                             f"const THEATRES={_bulk_theatres(opera=2)};", 1))
check("opera: two kind:\"opera\" venues fail (the surface would be doubled)",
      _rc != 0 and _OPERA_MSG in _out and "found 2" in _out)

_OPERA_WARN = "opera: OPERA_ON is true but the Опера и балет surface has 0 upcoming performances"
_FLAG_OFF = r"const OPERA_ON=/[?&]opera=1\b/.test(location.search)||false;"
_FLAG_ON = r"const OPERA_ON=/[?&]opera=1\b/.test(location.search)||true;"
_rc, _out = _run_out(_minimal_html(extra_js=_FLAG_ON))
check("opera: OPERA_ON true with 0 upcoming opera performances passes with a health warning",
      _rc == 0 and ("warning: " + _OPERA_WARN) in _out)
_rc, _out = _run_out(_minimal_html(extra_js=_FLAG_OFF))
check("opera: the same with OPERA_ON only behind ?opera=1 gives no warning", _rc == 0 and _OPERA_WARN not in _out)
_opera_shows = _json.loads(_bulk_shows()) + [{"id": "lebedovo-ezero", "title": "Лебедово езеро",
                                               "titleEn": "Swan Lake", "theatre": "opera"}]
_opera_perfs = _json.loads(_bulk_performances()) + [["lebedovo-ezero", _FUTURE, "19:00", "Голяма сцена", ""]]
_opera_page = _minimal_html(extra_js=_FLAG_ON, performances_override=_json.dumps(_opera_perfs, ensure_ascii=False)
                            ).replace(f"const SHOWS={_bulk_shows()};",
                                      "const SHOWS=" + _json.dumps(_opera_shows, ensure_ascii=False) + ";", 1)
_rc, _out = _run_out(_opera_page)
check("opera: OPERA_ON true with an upcoming opera performance gives no warning",
      _rc == 0 and "lebedovo-ezero" in _opera_page and _OPERA_WARN not in _out)
_past_perfs = _json.loads(_bulk_performances()) + [["lebedovo-ezero", "2025-01-01", "19:00", "Голяма сцена", ""]]
_rc, _out = _run_out(_opera_page.replace(_json.dumps(_opera_perfs, ensure_ascii=False),
                                         _json.dumps(_past_perfs, ensure_ascii=False), 1))
check("opera: a past opera performance does not count as upcoming (the warning stays)", _OPERA_WARN in _out)


# What the surface reads beyond the rows: genres, hallAreas, subtitle, facts (warnings when shown)
_rc, _out = _run_out(_opera_page)
check("opera shown: a production without genres, a stage without hallAreas, no subtitle and no facts are "
      "health warnings, never a failure",
      _rc == 0 and "warning: opera: 1 of 1 productions on stage carry no genre" in _out
      and "warning: opera: stage(s) without an address in THEATRES opera hallAreas" in _out
      and "warning: opera: none of 1 productions on stage has a subtitle" in _out
      and "warning: opera: none of 1 productions on stage has facts" in _out)
_rc, _out = _run_out(_opera_page.replace(_FLAG_ON, _FLAG_OFF, 1))
check("opera hidden: the same are notes (the flag flip's readiness), not warnings",
      _rc == 0 and "productions on stage carry no genre" in _out and "warning: opera:" not in _out)
_full = [dict(x, genres=["Балет"], subtitle="Балет от Адолф Адам", facts={"conductor": "Андрей Галанов"})
         if x.get("id") == "lebedovo-ezero" else x for x in _opera_shows]
_rc, _out = _run_out(_opera_page.replace(_json.dumps(_opera_shows, ensure_ascii=False), _json.dumps(_full, ensure_ascii=False), 1)
                     .replace(_json.dumps(_OPERA_VENUE, ensure_ascii=False).rstrip("}"),
                              _json.dumps(_OPERA_VENUE, ensure_ascii=False).rstrip("}")
                              + ', "hallAreas": {"Голяма сцена": "ул. „Врабча“ 1"}', 1))
check("opera shown: genres, hallAreas, subtitle and facts present -> none of those warnings",
      _rc == 0 and "warning: opera:" not in _out)


def _home_root(opera_page):
    """A file root whose index.html is the page and whose home copies are it too;
    opera_page: the home/opera/index.html text, or None for no file."""
    root = _make_file_root()
    page = _finish(_minimal_html())
    (root / "index.html").write_text(page, encoding="utf-8")
    for rel, text in (("home", page), ("home/theatre", page), ("home/opera", opera_page)):
        if text is None:
            continue
        (root / rel).mkdir(parents=True, exist_ok=True)
        (root / rel / "index.html").write_text(text, encoding="utf-8")
    return root


def _run_root(root):
    env = dict(os.environ, SOFIA_SKIP_SMOKE="1", SOFIA_SKIP_FRESHNESS="1", SOFIA_GA_MEASUREMENT_ID="",
               SOFIA_ROOT=str(root), SOFIA_HTML=str(root / "index.html"))
    r = subprocess.run([PYTHON, VERIFY], capture_output=True, text=True, env=env)
    return r.returncode, r.stdout + r.stderr


import shutil as _sh_op
_base_page = _finish(_minimal_html())
_r_ok = _home_root(_base_page.replace(f'content="{_SITE_URL_FOR_TEST}/"', f'content="{_SITE_URL_FOR_TEST}/home/opera/"', 1))
_rc_ok, _out_ok = _run_root(_r_ok)
check("opera: home/opera/index.html = index.html with its own address raises no home-copy problem",
      _rc_ok == 0 and "home/opera/" not in _out_ok)
_r_stale = _home_root(_base_page.replace("const EVENTS=[];", "const EVENTS=[];\nvar STALE=1;", 1))
_rc_st, _out_st = _run_root(_r_stale)
check("opera: a stale home/opera/index.html fails, by name",
      _rc_st != 0 and "home/opera/ is not this index.html" in _out_st)
_r_miss = _home_root(None)
_rc_m, _out_m = _run_root(_r_miss)
check("opera: a missing home/opera/index.html fails once the home copies are written",
      _rc_m != 0 and "home/opera/index.html missing" in _out_m)
for _r in (_r_ok, _r_stale, _r_miss):
    _sh_op.rmtree(_r, ignore_errors=True)

# ---------------------------------------------------------------------------
# hero_pick.py: the week's hero rotates (owner, 2026-12-04)
# ---------------------------------------------------------------------------
import hero_pick as _HP  # noqa: E402

def _hp_page(films, rows, shows=(), perfs=(), prem=None, theatres=(), plinks=()):
    return "\n".join([
        "const FILMS=" + _json.dumps(list(films), ensure_ascii=False) + ";",
        "const SHOWTIMES=" + _json.dumps(list(rows)) + ";",
        "const THEATRES=" + _json.dumps(list(theatres) or [{"id": "nt", "kind": "national"}, {"id": "opera", "kind": "opera"}]) + ";",
        "const SHOWS=" + _json.dumps(list(shows), ensure_ascii=False) + ";",
        "const PERFORMANCES=" + _json.dumps(list(perfs)) + ";",
        "const PLINKS=" + _json.dumps(list(plinks)) + ";",
        "const PREMIERES=" + _json.dumps(prem or {}) + ";"])

_hp_films = [{"id": "big-hit", "bg": "Голям хит", "en": "Big Hit"},
             {"id": "xmas", "bg": "Коледна история", "en": "A Christmas Story"},
             {"id": "fresh", "bg": "Нов филм", "en": "New Film"},
             {"id": "meh", "bg": "Слаб", "en": "Weak"}]
_hp_rows = [[f["id"], "v1", "2026-12-04", ["12:00", "15:00", "18:00", "21:00"]] for f in _hp_films]
_hp_tm = {"big-hit": {"imdb": 7.6, "imdbVotes": "22.8K", "trend": 1}, "fresh": {"imdb": 6.9, "imdbVotes": "5K"},
          "xmas": {"imdb": 7.0, "imdbVotes": "50K"}, "meh": {"imdb": 5.0, "imdbVotes": "9K"}}
_hp_page1 = _hp_page(_hp_films, _hp_rows, prem={"film:fresh": ["2026-12-04"]})
_hp_e, _hp_cur = _HP.pick(_hp_page1, _hp_tm, [], datetime.date(2026, 12, 4))
check("hero_pick: in December a Christmas title leads the cinema hero; the week runs Monday to Sunday",
      _hp_cur.get("cinema") == "xmas" and _hp_cur["from"] == "2026-11-30" and _hp_cur["to"] == "2026-12-06")
_hp_page_sep = _hp_page(_hp_films, [[r[0], r[1], "2026-09-04", r[3]] for r in _hp_rows], prem={"film:fresh": ["2026-09-04"]})
_hp_e2, _hp_cur2 = _HP.pick(_hp_page_sep, _hp_tm, [], datetime.date(2026, 9, 4))
check("hero_pick: out of season a premiere this week beats a merely trending film",
      _hp_cur2.get("cinema") == "fresh")
_hp_hist = [{"week": "2026-11-16", "cinema": "xmas"}, {"week": "2026-11-23", "cinema": "fresh"}]
_hp_e3, _hp_cur3 = _HP.pick(_hp_page1, _hp_tm, _hp_hist, datetime.date(2026, 12, 4))
check("hero_pick: a title picked in the last weeks is not picked again (the highly rated one is next)",
      _hp_cur3.get("cinema") == "big-hit")
_hp_e4, _hp_cur4 = _HP.pick(_hp_page1, _hp_tm, [{"week": "2026-11-30", "cinema": "meh"}], datetime.date(2026, 12, 4))
check("hero_pick: the week's pick stays for the week while it plays", _hp_cur4.get("cinema") == "meh")
_hp_e5, _hp_cur5 = _HP.pick(_hp_page1, _hp_tm, [{"week": "2026-11-30", "cinema": "gone"}], datetime.date(2026, 12, 4))
check("hero_pick: a week's pick that left the programme is replaced", _hp_cur5.get("cinema") == "xmas")
_hp_shows = [{"id": "lesh", "title": "Лешникотрошачката", "theatre": "opera", "genres": ["Балет"]},
             {"id": "aida", "title": "Аида", "theatre": "opera", "genres": ["Опера"]},
             {"id": "play", "title": "Пиеса", "theatre": "nt", "genres": ["Драма"]}]
_hp_perfs = [["lesh", "2026-12-05", "19:00", "", None, None], ["aida", "2026-12-05", "19:00", "", None, None],
             ["aida", "2026-12-06", "19:00", "", None, None], ["play", "2026-12-05", "19:00", "", None, None]]
_hp_pl = [["lesh", "2026-12-05", "19:00", "https://x/1"], ["aida", "2026-12-05", "19:00", "https://x/2"]]
_hp_e6, _hp_cur6 = _HP.pick(_hp_page([], [], _hp_shows, _hp_perfs, plinks=_hp_pl), {}, [], datetime.date(2026, 12, 4))
check("hero_pick: the Nutcracker leads opera and ballet in December; plays and opera stay apart",
      _hp_cur6.get("opera") == "lesh" and _hp_cur6.get("theatre") == "play")
check("hero_pick: whole-word keys do not match inside other words ('elf' in 'Delft')",
      _HP.seasonal(["Delft"], [], datetime.date(2026, 12, 4))[0] == 0
      and _HP.seasonal(["Elf"], [], datetime.date(2026, 12, 4))[0] == 2)

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
print()
if fails:
    print(f"{len(fails)} test(s) FAILED: " + ", ".join(fails))
    sys.exit(1)
print("all verify gate tests passed")
