"""
Run with:  python tests/test_parsers.py
Sample pages below are simplified copies of what each carrier page contained
in December 2026. If a carrier redesigns its page and the scraper starts
failing, paste the new page text into a fixture here and fix the parser until
this passes again.
"""
import copy
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import update_rates as ur  # noqa: E402

TODAY = date(2026, 12, 12)

NZPOST = """<html><body><nav>Home Parcels Business</nav>
<h1>Variable fuel rates</h1><h2>Domestic Courier VFR</h2><h3>2026</h3>
<table><tr><th>Month</th><th>VFR</th></tr>
<tr><td>December</td><td>8.80%</td></tr><tr><td>November</td><td>7.20%</td></tr>
<tr><td>October</td><td>6.50%</td></tr><tr><td>September</td><td>5.70%</td></tr>
<tr><td>August</td><td>7.40%</td></tr><tr><td>July</td><td>8.80%</td></tr>
<tr><td>June</td><td>10.80%</td></tr><tr><td>May</td><td>6.20%</td></tr>
<tr><td>April</td><td>2.90%</td></tr><tr><td>March</td><td>3.10%</td></tr>
<tr><td>February</td><td>3.30%</td></tr><tr><td>January</td><td>3.30%</td></tr></table>
<h2>Transport VFR</h2><h3>2026</h3>
<table><tr><td>November</td><td>36.45%</td></tr><tr><td>June</td><td>52.43%</td></tr>
<tr><td>April</td><td>17.10%</td></tr></table></body></html>"""

NZC = """<html><body><h2>Domestic VFF</h2><p>Current VFF: <strong>11.70</strong>%</p>
<table><tr><td>21 December 2026</td><td>11.70%</td></tr><tr><td>14 December 2026</td><td>11.90%</td></tr>
<tr><td>7 December 2026</td><td>12.30%</td></tr><tr><td>30 November 2026</td><td>12.90%</td></tr></table>
<h2>Temporary Service Continuity Surcharge</h2>
<table><tr><td>December 2026</td><td>1.1%</td></tr><tr><td>November 2026 (effective 26 Oct)</td><td>1.1%</td></tr>
<tr><td>October 2026</td><td>0.6%</td></tr><tr><td>September 2026</td><td>0.6%</td></tr></table>
<h2>Road User Charges</h2><table><tr><td>July 2020</td><td>3.50%</td></tr></table>
<h2>International VFF</h2><table><tr><td>7 December 2026</td><td>43.25%</td></tr>
<tr><td>30 November 2026</td><td>41.00%</td></tr></table></body></html>"""

POSTHASTE = """<html><body><h2>Domestic Variable Fuel Factor Table</h2>
<table><tr><td>$2.21</td><td>8.80%</td></tr><tr><td>$2.22 - $2.23</td><td>8.90%</td></tr></table>
<h2>Variable Fuel Factor</h2><table><tr><th>Implementation Date</th><th>VFF %</th></tr>
<tr><td>21 Dec 2026</td><td>11.70%</td></tr><tr><td>14 Dec 2026</td><td>11.90%</td></tr>
<tr><td>7 Dec 2026</td><td>12.30%</td></tr><tr><td>30 Nov 2026</td><td>12.90%</td></tr>
<tr><td>9 Mar 2026</td><td>7.90%</td></tr><tr><td>February 2026</td><td>8.20%</td></tr>
<tr><td>January 2026</td><td>8.20%</td></tr></table>
<h2>Road User Charges</h2><table><tr><td>June 2020</td><td>4.50%</td></tr><tr><td>July 2019</td><td>4.20%</td></tr></table>
<h2>Temporary Service Continuity Surcharge</h2><table><tr><td>October 2018</td><td>0.00%</td></tr></table>
</body></html>"""

ARAMEX = """<html><body><p>The Critical Service Continuity Surcharge (CSCS) at present is 0.0%.</p>
<h3>2026 Variable Fuel Rate</h3><table>
<tr><td>December</td><td>16.80%</td></tr><tr><td>November</td><td>14.38%</td></tr><tr><td>October</td><td>13.03%</td></tr>
<tr><td>September</td><td>11.32%</td></tr><tr><td>August</td><td>14.73%</td></tr><tr><td>July</td><td>16.60%</td></tr>
<tr><td>June</td><td>16.30%</td></tr><tr><td>May</td><td>10.25%</td></tr><tr><td>April</td><td>5.80%</td></tr>
<tr><td>March</td><td>6.06%</td></tr><tr><td>February</td><td>6.55%</td></tr><tr><td>January</td><td>6.48%</td></tr>
</table></body></html>"""

PAGES = {ur.URLS["nzpost"]: NZPOST, ur.URLS["nzcouriers"]: NZC,
         ur.URLS["posthaste"]: POSTHASTE, ur.URLS["aramex"]: ARAMEX}

BASE = json.loads((Path(__file__).resolve().parent.parent / "rates.json").read_text())


def fake_fetch(pages):
    def f(url):
        if url not in pages:
            raise ur.ParseError("not found")
        return pages[url]
    return f


def check(cond, msg):
    print(("PASS  " if cond else "FAIL  ") + msg)
    return cond


def main():
    ok = True

    # 1. Normal run: current rates parsed correctly
    d = copy.deepcopy(BASE)
    d["carriers"] = {}  # as if starting from nothing
    fails = ur.run(d, fake_fetch(PAGES), today=TODAY)
    c = d["carriers"]
    ok &= check(not fails, "no failures on good pages")
    ok &= check((c["nzpost"]["vff"], c["nzpost"]["tot"]) == (8.8, 9.4), f"NZ Post 8.80 + 0.60 = 9.40 ({c['nzpost']})")
    ok &= check((c["nzcouriers"]["vff"], c["nzcouriers"]["tcc"], c["nzcouriers"]["tot"]) == (11.7, 1.1, 16.3),
                f"NZ Couriers 11.70 + 3.50 + 1.10 = 16.30 ({c['nzcouriers']})")
    ok &= check((c["posthaste"]["vff"], c["posthaste"]["tot"]) == (11.7, 16.2), f"PostHaste 11.70 + 4.50 = 16.20 ({c['posthaste']})")
    ok &= check(c["castle"]["tot"] == 16.2, "Castle copies PostHaste")
    ok &= check((c["aramex"]["vff"], c["aramex"]["tcc"], c["aramex"]["tot"]) == (16.8, 0.0, 18.4),
                f"Aramex 16.80 + 1.60 + 0 = 18.40 ({c['aramex']})")
    ok &= check(c["nzcouriers"]["vff"] != 43.25, "NZ Couriers ignores the International table")
    ok &= check(c["nzpost"]["vff"] != 36.45, "NZ Post ignores the Transport table")

    # 2. A new week appears -> picked up and added to history
    d = copy.deepcopy(BASE)
    ph2 = POSTHASTE.replace("<tr><td>21 Dec 2026</td>", "<tr><td>28 Dec 2026</td><td>11.10%</td></tr><tr><td>21 Dec 2026</td>")
    pages = dict(PAGES); pages[ur.URLS["posthaste"]] = ph2
    ur.run(d, fake_fetch(pages), today=date(2026, 12, 28))
    ok &= check(d["carriers"]["posthaste"]["vff"] == 11.1, "new weekly rate (28 Dec) becomes current")
    ok &= check(any(h["d"] == "28 Dec 2026" for h in d["history"]["posthaste"]), "28 Dec added to history")
    ok &= check(sum(1 for h in d["history"]["posthaste"] if h["d"] == "21 Dec 2026") == 1, "no duplicate history rows")

    # 3. NZ Couriers: weekly rows don't get mixed into a month that has a monthly entry
    d = copy.deepcopy(BASE)
    ur.run(d, fake_fetch(PAGES), today=TODAY)
    nzc_nov = [h["d"] for h in d["history"]["nzcouriers"] if h["iso"].startswith("2026-11")]
    ok &= check(nzc_nov == ["Nov 2026"], f"NZ Couriers Nov stays one monthly entry ({nzc_nov})")

    # 4. One carrier page breaks -> others still update, broken one keeps last value as 'cached'
    d = copy.deepcopy(BASE)
    pages = dict(PAGES); pages[ur.URLS["aramex"]] = "<html><body>Access denied. Verify you are human.</body></html>"
    fails = ur.run(d, fake_fetch(pages), today=TODAY)
    ok &= check([k for k, _ in fails] == ["aramex"], "only Aramex reported as failed")
    ok &= check(d["carriers"]["aramex"]["source"] == "cached" and d["carriers"]["aramex"]["tot"] == 18.4,
                "Aramex keeps last good value, marked cached")
    ok &= check(d["carriers"]["nzpost"]["source"] == "live", "other carriers still live")

    # 5. Absurd number is refused
    d = copy.deepcopy(BASE)
    pages = dict(PAGES); pages[ur.URLS["nzpost"]] = NZPOST.replace("<td>December</td><td>8.80%</td>", "<td>December</td><td>38.80%</td>")
    fails = ur.run(d, fake_fetch(pages), today=TODAY)
    ok &= check([k for k, _ in fails] == ["nzpost"] and d["carriers"]["nzpost"]["vff"] == 8.8,
                "NZ Post jump of 30 points refused, old value kept")

    # 6. Stale page (old data only) is refused
    d = copy.deepcopy(BASE)
    fails = ur.run(d, fake_fetch(PAGES), today=date(2027, 8, 1))
    ok &= check(len(fails) == 4, "pages with only old dates are refused as stale")

    # 7. Page outage on every carrier
    d = copy.deepcopy(BASE)
    fails = ur.run(d, fake_fetch({}), today=TODAY)
    ok &= check(len(fails) == 4 and all(v["source"] == "cached" for v in d["carriers"].values()),
                "total outage -> everything cached, nothing blank")

    print("\nALL PASSED" if ok else "\nSOME TESTS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
