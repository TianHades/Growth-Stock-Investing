# -*- coding: utf-8 -*-
"""Fetch F10 profiles (EM2016 industry, listing date) for BSE and locally missing codes.

Only writes under GSI_OUTPUT_DIR/cache/eastmoney. Run after fetch_extra.py; scan.py stays offline.
(GSI_OUTPUT_DIR defaults to GSI_DATA_DIR, which defaults to ./data beside this file.)
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import pandas as pd
import requests

from fetch_extra import CACHE, DC_URL, UA, sha256_file

PROFILE_COLS = "SECUCODE,SECURITY_NAME_ABBR,EM2016,LISTING_DATE,SECURITY_TYPE,TRADE_MARKET,SECURITY_TYPE_CODE"
PROFILE_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"


def fetch_chunk(session, codes):
    filt = "(SECUCODE in (%s))" % ",".join('"%s"' % c for c in codes)
    p = dict(reportName="RPT_F10_BASIC_ORGINFO", columns=PROFILE_COLS, filter=filt,
             pageNumber=1, pageSize=500, sortTypes="", sortColumns="", source="HSF10", client="PC")
    last = None
    for i in range(5):
        try:
            j = session.get(PROFILE_URL, params=p, timeout=40).json()
            res = j.get("result")
            if res is None:
                raise RuntimeError(j.get("message"))
            return res["data"]
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    print("WARN chunk failed", codes[:2], last, flush=True)
    return []


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--fetch-date", default="2026-12-21")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args(argv)
    out = CACHE / args.fetch_date
    op = out / "profiles_supplement.parquet"
    if op.exists() and not args.refresh:
        print("cached", op)
        return 0
    bj = pd.read_parquet(out / "bse_list.parquet")
    bj["code"] = bj["code"].astype(str).str.zfill(6)
    codes = set(bj.loc[bj.code.str.startswith("920"), "code"])
    # any main-board code present in the freshly fetched statements but absent from master
    # CACHE is <output root>/cache/eastmoney; scan.py reads master from <output root>/cache/master.parquet.
    master = pd.read_parquet(CACHE.parent / "master.parquet")
    allcodes = set()
    for p in sorted(out.glob("GINCOME_*.parquet")):
        allcodes |= set(pd.read_parquet(p, columns=["SECUCODE"])["SECUCODE"].str[:6])
    main_missing = sorted(allcodes - set(master.code) - set(codes))
    codes |= set(main_missing)
    # Also fill names / EM2016 industry for master rows whose name or industry is absent.
    # EM2016 is the same taxonomy as master.sector, so this is a same-level mapping only.
    bad = master[master["name"].isna() | master["sector"].isna() | master["sector"].isin(["未分类", ""])]
    codes |= set(bad["code"].astype(str).str.zfill(6))
    codes = sorted(codes)
    secmap = {}
    for p in sorted(out.glob("GINCOME_*.parquet")):
        z = pd.read_parquet(p, columns=["SECUCODE"])
        for s in z["SECUCODE"].unique():
            secmap[s[:6]] = s
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Referer": "https://data.eastmoney.com/"})
    rows = []
    def to_sec(c):
        if c in secmap:
            return secmap[c]
        if c.startswith(("60", "68")):
            return c + ".SH"
        if c.startswith(("92", "83", "43", "87")):
            return c + ".BJ"
        return c + ".SZ"

    for i in range(0, len(codes), 80):
        chunk = [to_sec(c) for c in codes[i:i + 80]]
        d = fetch_chunk(s, chunk)
        rows.extend(d)
        print("profiles", i + len(d), "/", len(codes), flush=True)
        time.sleep(0.15)
    z = pd.DataFrame(rows)
    z = z[z["SECUCODE"].str.match(r"^\d{6}\.(SH|SZ|BJ)$", na=False)].drop_duplicates("SECUCODE")
    z["code"] = z["SECUCODE"].str[:6]
    z["list_date"] = pd.to_datetime(z["LISTING_DATE"], errors="coerce")
    z["em2016"] = z["EM2016"].str.split("-").str[1]
    z.to_parquet(op, index=False)
    print("saved", len(z), "profiles; missing dates", int(z.list_date.isna().sum()),
          "missing EM2016", int(z.em2016.isna().sum()), "->", op)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
