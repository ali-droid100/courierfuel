#!/usr/bin/env python3
"""
CourierFuel.nz rate updater.

Reads the public surcharge pages of five NZ couriers and writes rates.json,
which index.html loads. Runs on a schedule from GitHub Actions
(.github/workflows/update-rates.yml).

Design rules:
  * Never publish a guess. If a page can't be parsed, or a number looks wrong,
    keep the last good value, mark it "cached", and exit non-zero so GitHub
    emails the owner.
  * Parsing is by DATE + PERCENT pairs found in the page text, not by CSS
    selectors, so small layout changes don't break it.
  * RUC / temporary-charge values are read from the page when possible and
    sanity-checked against the last stored value.
"""
import argparse
import json
import logging
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
RATES_FILE = ROOT / "rates.json"

log = logging.getLogger("update_rates")

URLS = {
    "nzpost": "https://www.nzpost.co.nz/about-us/who-we-are/terms-of-business/variable-fuel-rates",
    "nzcouriers": "https://nzcouriers.co.nz/tools/surcharges/",
    "posthaste": "https://help.posthaste.co.nz/surcharges/",
    "aramex": "https://www.aramex.co.nz/tools/additional-fees-and-charges",
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CourierFuelBot/2.0; +https://courierfuel.nz)",
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-NZ,en;q=0.9",
}

# Used only if a page doesn't state the value and nothing is stored yet.
DEFAULT_RUC = {"nzpost": 0.60, "nzcouriers": 3.50, "posthaste": 4.50, "castle": 4.50, "aramex": 1.60}
DEFAULT_TCC = {"nzpost": 0.0, "nzcouriers": 1.10, "posthaste": 0.0, "castle": 0.0, "aramex": 0.0}

MAX_PCT = 40.0            # a domestic surcharge above this is treated as a mis-parse
MAX_JUMP = 12.0           # largest believable change in VFF between runs
MAX_AGE_DAYS = 120        # newest entry on a page must be at least this recent
HISTORY_KEEP = 150


class ParseError(Exception):
    pass


# ── Date / percent extraction ────────────────────────────────────────────────

MONTHS = (r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
          r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?")
MONTH_NUM = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}

EVENT = re.compile(
    # "December 2026 (effective 21st December)"  -> dated 21 Dec 2026
    rf"(?P<eff>\b(?P<m4>{MONTHS})\s+(?P<y4>20\d\d)\s*\(\s*effective\s+(?:from\s+)?(?P<d4>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m5>{MONTHS})\s*\))"
    rf"|(?P<dmy>\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m1>{MONTHS})\b,?\s+(?P<y1>20\d\d)\b)"
    rf"|(?P<my>\b(?P<m2>{MONTHS})\b\.?,?\s+(?P<y2>20\d\d)\b)"
    rf"|(?P<mon>(?<!\d )\b(?P<m3>{MONTHS})\b)"
    rf"|(?P<yr>\b(?P<y3>20\d\d)\b)"
    rf"|(?P<pct>(?P<p>\d+(?:\.\d+)?)\s*%)"
)

PAIR_MAX_GAP = 60  # characters allowed between a date and its percentage


def parse_events(text):
    """Return [(date, label, pct)] pairing every date with the first % after it."""
    out = []
    year = None
    pending = None  # (date, label, end_pos)
    for m in EVENT.finditer(text):
        try:
            if m.group("eff"):
                head_m, head_y = MONTH_NUM[m.group("m4")[:3]], int(m.group("y4"))
                day, eff_m = int(m.group("d4")), MONTH_NUM[m.group("m5")[:3]]
                eff_y = head_y - 1 if eff_m > head_m else head_y  # "Jan 2027 (effective 28th Dec)"
                year = head_y
                pending = (date(eff_y, eff_m, day), f"{day} {m.group('m5')[:3]} {eff_y}", m.end())
            elif m.group("dmy"):
                d, mo, y = int(m.group("d")), MONTH_NUM[m.group("m1")[:3]], int(m.group("y1"))
                year = y
                pending = (date(y, mo, d), f"{d} {m.group('m1')[:3]} {y}", m.end())
            elif m.group("my"):
                mo, y = MONTH_NUM[m.group("m2")[:3]], int(m.group("y2"))
                year = y
                pending = (date(y, mo, 1), f"{m.group('m2')[:3]} {y}", m.end())
            elif m.group("mon"):
                if year is None:
                    pending = None
                else:
                    mo = MONTH_NUM[m.group("m3")[:3]]
                    pending = (date(year, mo, 1), f"{m.group('m3')[:3]} {year}", m.end())
            elif m.group("yr"):
                year = int(m.group("y3"))
            elif m.group("pct"):
                if pending and m.start() - pending[2] <= PAIR_MAX_GAP:
                    out.append((pending[0], pending[1], float(m.group("p"))))
                pending = None
        except ValueError:  # impossible date such as 31 Feb
            pending = None
    return out


def first_run(entries):
    """Entries up to where the page starts repeating dates with different values
    (for example the International or Transport table that follows the Domestic one)."""
    seen = {}
    run = []
    for dt, label, pct in entries:
        if dt in seen:
            if abs(seen[dt] - pct) < 1e-9:
                continue
            break
        seen[dt] = pct
        run.append((dt, label, pct))
    return run


def plausible(entries):
    return [e for e in entries if 0 < e[2] <= MAX_PCT]


def latest(entries):
    return max(entries, key=lambda e: e[0])


def usable(entries, today, max_age_days=400):
    """Only rates already in effect today (carriers publish ahead of time) and not ancient."""
    return [e for e in entries if e[0] <= today and (today - e[0]).days <= max_age_days]


def check_fresh(entry, today):
    age = (today - entry[0]).days
    if age > MAX_AGE_DAYS:
        raise ParseError(f"newest entry on page is {entry[1]} ({age} days old) - layout probably changed")


def html_to_text(html):
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript", "svg"]):
        t.decompose()
    text = soup.get_text(" ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", text)


def section_latest(text, heading_re, lo, hi, window=900, stop_re=None):
    """Latest dated percentage in the text that follows a heading
    (optionally cut off where the next section starts)."""
    for m in re.finditer(heading_re, text):
        chunk = text[m.end(): m.end() + window]
        if stop_re:
            s = re.search(stop_re, chunk)
            if s:
                chunk = chunk[: s.start()]
        entries = [e for e in parse_events(chunk) if lo <= e[2] <= hi]
        if entries:
            return latest(entries)[2]
    return None


def resolve(text, heading_re, prev_value, default, lo, hi, tol, what, stop_re=None):
    """Value from the page if it is close to what we had; otherwise what we had."""
    base = prev_value if prev_value is not None else default
    found = section_latest(text, heading_re, lo, hi, stop_re=stop_re)
    if found is None:
        return base
    if abs(found - base) <= tol:
        return found
    log.warning("%s: page says %.2f but stored value is %.2f - keeping stored", what, found, base)
    return base


RUC_RE = r"Road User Charges?|\bRUC\b"
TSC_RE = r"Temporary Service Continuity|\bTSC\b"


# ── Per-carrier parsers: (text, prev_record, today) -> (record, entries) ──────

def _record(vff, ruc, tcc, label):
    return {"vff": round(vff, 2), "ruc": round(ruc, 2), "tcc": round(tcc, 2),
            "tot": round(vff + ruc + tcc, 2), "effective": label}


def _prev(prev, field):
    return None if not prev else prev.get(field)


def parse_nzpost(text, prev, today):
    entries = usable(plausible(first_run(parse_events(text))), today)
    if not entries:
        raise ParseError("no month/percent rows found")
    cur = latest(entries)
    check_fresh(cur, today)
    ruc = resolve(text, RUC_RE, _prev(prev, "ruc"), DEFAULT_RUC["nzpost"], 0, 3, 0.5, "NZ Post RUC")
    return _record(cur[2], ruc, 0.0, cur[1]), entries


NZC_VFF_HEADING = r"(?i)fuel factor[^A-Za-z]{0,6}for\s+Domestic"
NZC_AFTER_VFF = r"Road User Charge|Temporary Service Continuity|International"


def parse_nzcouriers(text, prev, today):
    # Only look at the Domestic VFF table: from its heading to the next section.
    scope = text
    h = re.search(NZC_VFF_HEADING, text)
    if h:
        scope = text[h.end(): h.end() + 2500]
        stop = re.search(NZC_AFTER_VFF, scope)
        if stop:
            scope = scope[: stop.start()]
    dated = [e for e in parse_events(scope) if len(e[1].split()) == 3]   # weekly rows, e.g. "21 Dec 2026"
    entries = usable(plausible(first_run(dated)), today)
    if not entries:
        raise ParseError("no dated weekly rows found in the Domestic table")
    cur = latest(entries)
    check_fresh(cur, today)
    ruc = resolve(text, RUC_RE, _prev(prev, "ruc"), DEFAULT_RUC["nzcouriers"], 0, 8, 1.5,
                  "NZ Couriers RUC", stop_re=r"Temporary Service Continuity|International|fuel factor")
    tcc = resolve(text, TSC_RE, _prev(prev, "tcc"), DEFAULT_TCC["nzcouriers"], 0, 5, 2.0,
                  "NZ Couriers TSC", stop_re=r"Road User Charge|International|fuel factor")
    return _record(cur[2], ruc, tcc, cur[1]), entries


def parse_posthaste(text, prev, today):
    entries = usable(plausible(first_run(parse_events(text))), today)
    if not entries:
        raise ParseError("no dated VFF rows found")
    cur = latest(entries)
    check_fresh(cur, today)
    ruc = resolve(text, RUC_RE, _prev(prev, "ruc"), DEFAULT_RUC["posthaste"], 0, 8, 1.5, "PostHaste RUC")
    tcc = resolve(text, TSC_RE, _prev(prev, "tcc"), DEFAULT_TCC["posthaste"], 0, 5, 2.0, "PostHaste TSC")
    return _record(cur[2], ruc, tcc, cur[1]), entries


def parse_aramex(text, prev, today):
    entries = usable(plausible(first_run(parse_events(text))), today)
    if not entries:
        raise ParseError("no month/percent rows found")
    cur = latest(entries)
    check_fresh(cur, today)
    ruc = resolve(text, RUC_RE, _prev(prev, "ruc"), DEFAULT_RUC["aramex"], 0, 5, 1.0, "Aramex RUC")
    cscs = DEFAULT_TCC["aramex"] if not prev else prev.get("tcc", 0.0)
    m = re.search(r"CSCS\)?[^%]{0,120}?(\d+(?:\.\d+)?)\s*%", text)
    if m and 0 <= float(m.group(1)) <= 5:
        cscs = float(m.group(1))
    return _record(cur[2], ruc, cscs, cur[1]), entries


PARSERS = {
    "nzpost": parse_nzpost,
    "nzcouriers": parse_nzcouriers,
    "posthaste": parse_posthaste,
    "aramex": parse_aramex,
}


# ── History handling ─────────────────────────────────────────────────────────

def _is_monthly_label(label):
    return len(label.split()) == 2


def _ym(iso):
    return iso[:7]


def merge_history(history, entries, ruc, tcc):
    """Add new dated entries. Existing entries are kept; a corrected VFF updates in place.
    A month that already has a monthly entry never gets weekly entries mixed in (and vice versa)."""
    by_label = {h["d"]: h for h in history}
    for dt, label, vff in entries:
        if label in by_label:
            h = by_label[label]
            if h.get("vff") is not None and abs(h["vff"] - vff) > 1e-9:
                h["vff"] = round(vff, 2)
                h["tot"] = round(vff + (h.get("ruc") or 0) + (h.get("tcc") or 0), 2)
            continue
        iso = dt.isoformat()
        clash = any(_ym(h["iso"]) == _ym(iso) and _is_monthly_label(h["d"]) != _is_monthly_label(label)
                    for h in by_label.values())
        if clash:
            continue
        entry = {"d": label, "iso": iso, "vff": round(vff, 2), "ruc": round(ruc, 2),
                 "tcc": round(tcc, 2), "tot": round(vff + ruc + tcc, 2)}
        by_label[label] = entry
    merged = sorted(by_label.values(), key=lambda h: h["iso"])
    return merged[-HISTORY_KEEP:]


# ── Fetching ─────────────────────────────────────────────────────────────────

def fetch(url, tries=3):
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            r.raise_for_status()
            return r.text
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3 * (i + 1))
    raise ParseError(f"could not fetch {url}: {last}")


# ── Main ─────────────────────────────────────────────────────────────────────

def run(data, fetch_fn=fetch, today=None, now=None):
    """Update `data` in place. Returns list of (carrier, error) failures."""
    today = today or datetime.now(ZoneInfo("Pacific/Auckland")).date()
    now = now or datetime.now(timezone.utc)
    carriers = data.setdefault("carriers", {})
    history = data.setdefault("history", {})
    status = {}
    failures = []
    changed = False

    for key in list(history):   # drop any rows dated in the future (not yet in effect)
        history[key] = [h for h in history[key] if h["iso"] <= today.isoformat()]

    for key, parser in PARSERS.items():
        prev = carriers.get(key)
        try:
            text = html_to_text(fetch_fn(URLS[key]))
            rec, entries = parser(text, prev, today)
            if prev and prev.get("vff") is not None and abs(rec["vff"] - prev["vff"]) > MAX_JUMP:
                raise ParseError(f"VFF jumped {prev['vff']} -> {rec['vff']}; refusing to publish")
            rec["source"] = "live"
            history[key] = merge_history(history.get(key, []), entries, rec["ruc"], rec["tcc"])
            if not prev or any(prev.get(f) != rec[f] for f in ("vff", "ruc", "tcc", "tot", "effective")):
                changed = True
            carriers[key] = rec
            status[key] = {"ok": True}
            log.info("%-11s %s  VFF %.2f + RUC %.2f + TC %.2f = %.2f", key, rec["effective"],
                     rec["vff"], rec["ruc"], rec["tcc"], rec["tot"])
        except Exception as e:  # noqa: BLE001
            log.error("%s FAILED: %s", key, e)
            failures.append((key, str(e)))
            status[key] = {"ok": False, "error": str(e)}
            if prev:
                prev["source"] = "cached"

    # Castle Parcels publishes the same rate as PostHaste (Freightways group).
    if status.get("posthaste", {}).get("ok"):
        castle = dict(carriers["posthaste"])
        castle["source"] = "live"
        carriers["castle"] = castle
        history["castle"] = [dict(h) for h in history["posthaste"]]
        status["castle"] = {"ok": True}
    else:
        if carriers.get("castle"):
            carriers["castle"]["source"] = "cached"
        status["castle"] = {"ok": False, "error": "PostHaste source failed"}

    data["status"] = status
    data["last_checked"] = now.isoformat(timespec="seconds")
    if changed or not data.get("last_updated"):
        data["last_updated"] = data["last_checked"]
    return failures


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="print results, don't write rates.json")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    data = json.loads(RATES_FILE.read_text())
    failures = run(data)
    if not args.dry_run:
        RATES_FILE.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    if failures:
        print("\nFailed carriers:", ", ".join(k for k, _ in failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
