# -*- coding: utf-8 -*-
"""Optional network supplement for the breadth scanner (only writes GSI_OUTPUT_DIR/cache/eastmoney).

English: fetch Eastmoney public snapshots for (1) the current A-share universe incl. BSE
and (2) all three-statement report-date rows.  The scanner gives priority to the local
GSI_DATA_DIR rows; this cache is only used for codes missing locally (BSE, new listings).

Usage (from any cwd):
    python fetch_extra.py --fetch-date 2026-12-21
    python fetch_extra.py --fetch-date 2026-12-21 --refresh
Offline scans never call this module.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

import pandas as pd
import requests

HERE = Path(__file__).resolve().parent
DATA_ROOT = Path(os.environ.get("GSI_DATA_DIR") or HERE / "data").expanduser()
OUTPUT_ROOT = Path(os.environ.get("GSI_OUTPUT_DIR") or DATA_ROOT).expanduser()
CACHE = OUTPUT_ROOT / "cache" / "eastmoney"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"

INCOME_DATES = ["2025-03-31", "2025-06-30", "2025-09-30", "2026-03-31", "2026-06-30", "2026-09-30"]
CASH_DATES = ["2025-06-30", "2025-09-30", "2026-06-30", "2026-09-30"]

INCOME_COLS = ("SECUCODE,SECURITY_TYPE_CODE,SECURITY_NAME_ABBR,REPORT_DATE,NOTICE_DATE,UPDATE_DATE,"
               "ORG_TYPE,TOTAL_OPERATE_INCOME,OPERATE_COST,PARENT_NETPROFIT,DEDUCT_PARENT_NETPROFIT,"
               "OPERATE_PROFIT,INVEST_INCOME")
CASH_COLS = ("SECUCODE,SECURITY_TYPE_CODE,SECURITY_NAME_ABBR,REPORT_DATE,NOTICE_DATE,UPDATE_DATE,"
             "NETCASH_OPERATE,CONSTRUCT_LONG_ASSET,SALES_SERVICES")

DC_URL = "https://datacenter.eastmoney.com/api/data/v1/get"
CLIST_URL = "https://push2.eastmoney.com/api/qt/clist/get"
CLIST_FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"  # SH/SZ main+ChiNext+STAR+BSE


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def get_json(session: requests.Session, url: str, params: dict, tries: int = 6):
    last = None
    for i in range(tries):
        try:
            r = session.get(url, params=params, timeout=40)
            r.raise_for_status()
            j = r.json()
            if j is None or ("result" not in j and "data" not in j):
                raise ValueError("unexpected payload: %s" % r.text[:200])
            return j
        except Exception as e:  # retry only network/transient payload failures
            last = e
            time.sleep(min(1.5 * (2 ** i), 12))
    raise RuntimeError("request failed: %s %s" % (last, url))


def fetch_clist(session: requests.Session) -> pd.DataFrame:
    rows, total, pn = [], None, 1
    while True:
        p = dict(pn=pn, pz=100, po=1, np=1, fltt=2, invt=2, fid="f12", fs=CLIST_FS,
                 fields="f12,f13,f14,f100,f26")
        j = get_json(session, CLIST_URL, p, tries=2)
        d = j["data"]
        total = int(d["total"])
        diff = d.get("diff") or []
        if not diff:
            break
        rows.extend(diff)
        if len(rows) >= total or pn > 100:
            break
        pn += 1
        time.sleep(0.12)
    u = pd.DataFrame(rows).copy()
    for c in ("f12", "f14", "f100", "f26"):
        u[c] = u[c].astype(str)
    u = u.rename(columns={"f12": "code", "f14": "name", "f100": "sector_f100", "f26": "list_date"})
    u["list_date"] = pd.to_datetime(u["list_date"], errors="coerce")
    u["code"] = u["code"].str.zfill(6)
    u = u[["code", "name", "sector_f100", "list_date", "f13"]].drop_duplicates("code")
    if len(u) < total:
        raise RuntimeError("clist incomplete %d/%d" % (len(u), total))
    return u.sort_values("code").reset_index(drop=True)


def fetch_statement(session: requests.Session, kind: str, report_date: str) -> pd.DataFrame:
    columns = INCOME_COLS if kind == "GINCOME" else CASH_COLS
    report_name = "RPT_F10_FINANCE_" + kind
    base = dict(reportName=report_name, columns=columns, pageSize=500,
                filter='(REPORT_DATE=\'%s\')(SECURITY_TYPE_CODE="058001001")' % report_date,
                sortColumns="SECUCODE", sortTypes="1")
    first = get_json(session, DC_URL, dict(base, pageNumber=1))
    res = first["result"]
    pages = int(res["pages"])
    count = int(res["count"])
    parts = list(res["data"])
    for pn in range(2, pages + 1):
        j = get_json(session, DC_URL, dict(base, pageNumber=pn))
        d = j["result"]["data"]
        if not d:
            raise RuntimeError("%s %s page %d empty" % (kind, report_date, pn))
        parts.extend(d)
        time.sleep(0.10)
    z = pd.DataFrame(parts)
    raw_n = len(z)
    # A1xxxx/A2xxxx are NEEQ (新三板) placeholder codes returned by this endpoint;
    # they are not exchange-listed A shares and must never enter the universe.
    z = z[z["SECUCODE"].astype(str).str.match(r"^\d{6}\.(SH|SZ|BJ)$", na=False)].copy()
    if not z["SECUCODE"].is_unique:
        raise RuntimeError("duplicate SECUCODE in %s %s" % (kind, report_date))
    if len(parts) != count:
        raise RuntimeError("page count mismatch %s %s %d/%d" % (kind, report_date, len(parts), count))
    z["code"] = z["SECUCODE"].str[:6]
    return z, dict(kind=kind, report_date=report_date, api_count=count, raw_rows=raw_n,
                   kept_rows=int(len(z)), pages=pages)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fetch-date", default=dt.date.today().isoformat(),
                    help="cache snapshot date tag (YYYY-MM-DD); default today")
    ap.add_argument("--refresh", action="store_true", help="re-fetch and replace existing files")
    ap.add_argument("--universe-only", action="store_true")
    args = ap.parse_args(argv)
    out = CACHE / args.fetch_date
    out.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Referer": "https://data.eastmoney.com/"})
    log_path = out / "fetch_manifest.json"
    manifest = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {
        "fetch_date": args.fetch_date, "sources": {}, "files": {}}
    manifest["sources"]["clist"] = dict(url=CLIST_URL, fs=CLIST_FS,
                                        fields="f12,f13,f14,f100,f26")
    manifest["sources"]["datacenter"] = dict(url=DC_URL, reportName="RPT_F10_FINANCE_GINCOME|GCASHFLOW",
                                             filter_report_date_and_type="SECURITY_TYPE_CODE=058001001")
    manifest["note"] = ("Eastmoney public snapshot. NEEQ A1/A2 placeholder codes dropped. "
                        "BSE = codes ending .BJ from the same request. Local GSI_DATA_DIR rows have priority in scan.")

    def register(path: Path):
        manifest["files"][path.name] = dict(sha256=sha256_file(path), bytes=path.stat().st_size)

    upath = out / "universe.parquet"
    if args.refresh or not upath.exists():
        # The push2 quote host is occasionally rate-limited (HTTP 502).  Statements live on a
        # different host, so a universe failure must not block the much more important report fetch.
        try:
            u = fetch_clist(s)
            u.to_parquet(upath, index=False)
            register(upath)
            print("universe", len(u), "->", upath, flush=True)
        except Exception as e:
            print("WARN universe fetch failed (will retry next run): %s" % e, flush=True)
            if args.universe_only:
                return 2
    else:
        print("universe cached", upath, flush=True)
    if args.universe_only:
        log_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0

    jobs = [(k, d) for k, ds in (("GINCOME", INCOME_DATES), ("GCASHFLOW", CASH_DATES))
            for d in ds]
    for kind, report_date in jobs:
        path = out / ("%s_%s.parquet" % (kind, report_date))
        if path.exists() and not args.refresh:
            register(path)
            print("cached", kind, report_date, flush=True)
            continue
        z, info = fetch_statement(s, kind, report_date)
        tmp = path.with_suffix(".parquet.tmp")
        z.to_parquet(tmp, index=False)
        tmp.replace(path)
        register(path)
        manifest.setdefault("rows", {})[path.stem] = info
        # persist after every successful file so an interrupted run can resume
        log_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print("fetched", kind, report_date, len(z), flush=True)
    manifest["fetched_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    log_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("done ->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
