#!/usr/bin/env python3
"""Daily mutual fund data for the MoneyEnlight app (run by GitHub Actions).

Writes into prices/:
  mf_nav.txt                AMFI NAVAll.txt as published (fund list + latest NAV)
  mf_daily.json             {"updated": ..., "funds": {code: [nav, date,
                            prev_nav, prev_date]}} so the app can show each
                            fund's change since the previous NAV
  mf_start_<year>.json      {code: nav} on 31 Dec of <year> (or the last day
                            before it with a NAV): the base for that year's
                            return. Written once; it never changes.

Uses only AMFI's official public files. Keeps the previous files when a
download fails or looks wrong, so the app keeps the last good data.
"""

import datetime as dt
import json
import os
import subprocess
import sys

OUT = "prices"
NAV_ALL = "https://portal.amfiindia.com/spages/NAVAll.txt"
HISTORY = (
    "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx"
    "?frmdt={d}&todt={d}"
)
MONTHS = {m: i + 1 for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split())}


def fetch(url: str) -> str:
    """Downloads with curl, which uses the system certificate store."""
    out = subprocess.run(
        ["curl", "-fsSL", "--max-time", "120", "-A", "Mozilla/5.0", url],
        capture_output=True,
        check=True,
    )
    return out.stdout.decode("utf-8", errors="replace")


def parse_date(raw: str) -> str | None:
    """'04-Dec-2026' → '2026-12-04'."""
    try:
        d, m, y = raw.strip().split("-")
        return dt.date(int(y), MONTHS[m.lower()[:3]], int(d)).isoformat()
    except (ValueError, KeyError):
        return None


def parse_navs(text: str) -> dict[str, tuple[float, str]]:
    """Scheme code → (NAV, ISO date) from NAVAll.txt or a history report.

    Both are ';'-separated with the code first and NAV, date last."""
    navs = {}
    for line in text.splitlines():
        cols = [c.strip() for c in line.split(";")]
        if len(cols) < 6 or not cols[0].isdigit():
            continue
        try:
            nav = float(cols[-2].replace(",", ""))
        except ValueError:
            continue
        date = parse_date(cols[-1])
        if nav > 0 and date:
            navs[cols[0]] = (nav, date)
    return navs


def write(path: str, content: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def update_latest() -> None:
    try:
        text = fetch(NAV_ALL)
    except Exception as e:  # noqa: BLE001
        print(f"::warning::NAVAll download failed, keeping old copy: {e}")
        return
    navs = parse_navs(text)
    if len(navs) < 5000:
        print(f"::warning::NAVAll has only {len(navs)} NAVs, keeping old copy")
        return
    write(os.path.join(OUT, "mf_nav.txt"), text)

    # Roll today's NAV into "previous" only when a fund has a newer date.
    daily_path = os.path.join(OUT, "mf_daily.json")
    old = {}
    if os.path.exists(daily_path):
        with open(daily_path, encoding="utf-8") as f:
            old = json.load(f).get("funds", {})
    if not old:
        old = bootstrap_previous(navs)
    funds = {}
    for code, (nav, date) in navs.items():
        prev = old.get(code)
        if prev and date > prev[1]:
            funds[code] = [nav, date, prev[0], prev[1]]
        elif prev and date == prev[1]:
            funds[code] = [nav, date, prev[2], prev[3]]
        else:
            funds[code] = [nav, date, None, None]  # new fund or first run
    write(daily_path, json.dumps(
        {"updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
         "funds": funds},
        separators=(",", ":"),
    ))
    with_prev = sum(1 for v in funds.values() if v[2] is not None)
    print(f"mf_nav.txt: {len(navs)} NAVs; mf_daily.json: {with_prev} with a previous NAV")


def bootstrap_previous(navs: dict[str, tuple[float, str]]) -> dict:
    """First run only: the previous trading day's NAVs from AMFI's history,
    in mf_daily.json's shape, so day one already shows daily changes."""
    dates = [d for _, d in navs.values()]
    latest = max(set(dates), key=dates.count)  # the day most funds are on
    day = dt.date.fromisoformat(latest)
    for back in range(1, 8):
        prev_day = day - dt.timedelta(days=back)
        try:
            hist = parse_navs(fetch(HISTORY.format(d=prev_day.strftime("%d-%b-%Y"))))
        except Exception as e:  # noqa: BLE001
            print(f"::warning::NAV history for {prev_day} failed: {e}")
            return {}
        if len(hist) > 5000:
            print(f"Previous NAVs from {prev_day}: {len(hist)}")
            # Stored as "current" so the roll-over above makes them previous.
            return {c: [n, d, None, None] for c, (n, d) in hist.items()}
    return {}


def ensure_year_start(year: int) -> None:
    path = os.path.join(OUT, f"mf_start_{year}.json")
    if os.path.exists(path):
        return
    # 31 Dec may be a holiday: use the last day before it with NAVs.
    for back in range(0, 7):
        day = dt.date(year, 12, 31) - dt.timedelta(days=back)
        try:
            navs = parse_navs(fetch(HISTORY.format(d=day.strftime("%d-%b-%Y"))))
        except Exception as e:  # noqa: BLE001
            print(f"::warning::NAV history for {day} failed: {e}")
            return
        if len(navs) > 5000:
            write(path, json.dumps(
                {"date": day.isoformat(),
                 "navs": {c: n for c, (n, _) in navs.items()}},
                separators=(",", ":"),
            ))
            print(f"{path}: {len(navs)} NAVs on {day}")
            return
    print(f"::warning::No NAV history found for the end of {year}")


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    update_latest()
    ensure_year_start(dt.date.today().year - 1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
