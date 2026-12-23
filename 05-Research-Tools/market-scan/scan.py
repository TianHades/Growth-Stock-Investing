#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""沪深北全市场单季收入/扣非/毛利率/现金流宽度扫描（离线优先，可重复运行）.

路径由环境变量控制（详见 README.md）:
    GSI_DATA_DIR    输入根目录；缺省为本脚本旁的 ./data
    GSI_OUTPUT_DIR  派生输出根目录；缺省与 GSI_DATA_DIR 相同

用法（在任意 cwd 下）:
    python scan.py run                 # 运行 config.json 中全部批次
    python scan.py run --quarters 2026Q3
    python scan.py run --replace        # 输入/代码已变时显式归档旧批次后覆盖
    python scan.py verify               # 校验输出字段、编码、manifest 哈希

设计要点:
  * GSI_DATA_DIR 中的本地报表优先；只对本地没有的代码使用 GSI_OUTPUT_DIR/cache/eastmoney/<snapshot> 的公开快照补数。
  * 手工离线增量/未来季度：把完整快照 parquet 放进 GSI_DATA_DIR/inputs/（优先于本地与 cache），
    在 config.json 的 batches 中增加批次，再运行 run。inputs 文件优先时被视为完整快照，不做混合。
  * 缺数绝不当 0；状态非“可比”的公司保留在 公司.csv 但剔除行业聚合。
  * 主口径严格截止日：公告日 > cutoff 或任一输入 UPDATE_DATE > cutoff 均剔除（status 写明原因），
    同时在 manifest/说明中给出剔除数。
  * 版本保护：manifest 记录所有输入 sha256 + 配置/代码指纹；指纹不同且已有输出时拒绝覆盖，需 --replace。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
DATA_ROOT = Path(os.environ.get("GSI_DATA_DIR") or HERE / "data").expanduser()
OUTPUT_ROOT = Path(os.environ.get("GSI_OUTPUT_DIR") or DATA_ROOT).expanduser()
CONFIG_PATH = HERE / "config.json"
CODE_VERSION = "1.1.0"
BSE_PREFIX = "920"

REQUIRED_COMPANY = ["code", "name", "sector", "notice", "sales_yoy", "profit_better", "gross_delta",
                    "core", "revenue", "cash_better", "status"]
REQUIRED_INDUSTRY = ["sector", "n", "sales_median", "growth_share", "profit_share", "gross_share",
                     "both_share", "cash_share"]

DEFAULT_CONFIG = {
    "version": CODE_VERSION,
    "snapshot": "2026-12-21",
    "local_data": ".",
    "master": "cache/master.parquet",
    "meta": "cache/meta.parquet",
    "inputs_dir": "inputs",
    "batches": {
        "2026Q2": {"report_date": "2026-06-30", "cutoff": "2026-08-31"},
        "2026Q3": {"report_date": "2026-09-30", "cutoff": "2026-10-31"},
    },
    "alias": {},
    "growth_threshold": 0.15,
    "small_sample_n": 10,
    "financial_sectors": ["银行", "非银行金融", "保险", "证券", "多元金融", "互联网金融", "金融服务", "期货"],
    "qoq_previous": {"2026Q3": "2026Q2"},
    "round_digits": 6,
}


# ----------------------------------------------------------------------------- utils
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_config(config_path: Path | None = None) -> dict:
    p = config_path or CONFIG_PATH
    if p.exists():
        cfg = json.loads(p.read_text(encoding="utf-8"))
    else:
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    for k, v in DEFAULT_CONFIG.items():
        cfg.setdefault(k, v)
    return cfg


def quarter_label(date_str: str) -> str:
    d = pd.Timestamp(date_str)
    return "%dQ%d" % (d.year, (d.month - 1) // 3 + 1)


def market_of(code: str) -> str:
    if code.startswith(BSE_PREFIX):
        return "北交所"
    if code.startswith("68"):
        return "科创板"
    if code.startswith("30"):
        return "创业板"
    if code.startswith(("60",)):
        return "沪市主板"
    if code.startswith(("00",)):
        return "深市主板"
    return "其他"


def batch_dates(report_date: str) -> dict:
    """Return the statement dates needed for one reporting quarter."""
    r = pd.Timestamp(report_date)
    if r.month == 3:
        cur_begin = prev_begin = None
    elif r.month == 6:
        cur_begin = pd.Timestamp(r.year, 3, 31)
        prev_begin = pd.Timestamp(r.year - 1, 3, 31)
    elif r.month == 9:
        cur_begin = pd.Timestamp(r.year, 6, 30)
        prev_begin = pd.Timestamp(r.year - 1, 6, 30)
    elif r.month == 12:
        cur_begin = pd.Timestamp(r.year, 9, 30)
        prev_begin = pd.Timestamp(r.year - 1, 9, 30)
    else:
        raise ValueError("report_date must be quarter end: %s" % report_date)
    prev = pd.Timestamp(r.year - 1, r.month, r.day)

    def ds(x):
        return None if x is None else x.strftime("%Y-%m-%d")

    return dict(report=ds(r), begin=ds(cur_begin), prev=ds(prev), prev_begin=ds(prev_begin))


# ----------------------------------------------------------------------------- data access
class Store:
    """Statement loader: GSI_DATA_DIR/inputs override > local_data > cached public-API supplement."""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.local_data = (DATA_ROOT / cfg["local_data"]).expanduser()
        self.cache = OUTPUT_ROOT / "cache" / "eastmoney" / cfg["snapshot"]
        self.inputs = (DATA_ROOT / cfg["inputs_dir"]).expanduser()
        self.used: set[Path] = set()
        self._memo: dict[tuple[str, str], pd.DataFrame] = {}

    def table(self, kind: str, date: str) -> pd.DataFrame:
        key = (kind, date)
        if key in self._memo:
            return self._memo[key]
        name = "%s_%s.parquet" % (kind, date)
        inp = self.inputs / name
        frames = []
        if inp.exists():
            z = pd.read_parquet(inp).copy()
            if "code" not in z.columns:
                z["code"] = z["SECUCODE"].astype(str).str[:6]
            z["_src"] = "inputs"
            self.used.add(inp)
            frames.append(z)
        else:
            lp = self.local_data / name
            if lp.exists():
                z = pd.read_parquet(lp).copy()
                if "code" not in z.columns:
                    z["code"] = z["SECUCODE"].astype(str).str[:6]
                z["_src"] = "local"
                self.used.add(lp)
                frames.append(z)
            cp = self.cache / name
            if cp.exists():
                a = pd.read_parquet(cp).copy()
                if "code" not in a.columns:
                    a["code"] = a["SECUCODE"].astype(str).str[:6]
                a["code"] = a["code"].astype(str).str.zfill(6)
                a["_src"] = "api"
                self.used.add(cp)
                if frames:
                    have = set(frames[0]["code"]) if "code" in frames[0].columns else set(frames[0]["SECUCODE"].astype(str).str[:6])
                    a = a[~a["code"].isin(have)]
                frames.append(a)
        if not frames:
            raise FileNotFoundError("缺少离线输入 %s（查找 %s 与 %s）" % (name, self.inputs, self.local_data))
        z = pd.concat(frames, ignore_index=True, sort=False)
        if "code" not in z.columns:
            z["code"] = z["SECUCODE"].astype(str).str[:6]
        z["code"] = z["code"].astype(str).str.zfill(6)
        if "SECUCODE" not in z.columns:
            z["SECUCODE"] = z["code"] + (".BJ" if True else "")
        if "REPORT_DATE" in z.columns and z["REPORT_DATE"].notna().any():
            rd = pd.to_datetime(z["REPORT_DATE"], errors="coerce").dt.strftime("%Y-%m-%d")
            bad = rd.notna() & (rd != date)
            if bad.any():
                raise ValueError("%s contains REPORT_DATE != %s" % (name, date))
        if z["code"].duplicated().any():
            dup = z.loc[z["code"].duplicated(), "code"].head().tolist()
            raise ValueError("duplicate code in %s: %s" % (name, dup))
        for c in ("NOTICE_DATE", "UPDATE_DATE"):
            if c in z.columns:
                z[c] = pd.to_datetime(z[c], errors="coerce")
        self._memo[key] = z
        return z


def build_universe(cfg: dict, store: Store, cutoff: str) -> pd.DataFrame:
    """As-of-cutoff listed universe: master active-by-trade & IPO<=cutoff + BSE listed<=cutoff."""
    cut = pd.Timestamp(cutoff)
    master_p = (OUTPUT_ROOT / cfg["master"]).expanduser()
    meta_p = (OUTPUT_ROOT / cfg["meta"]).expanduser()
    master = pd.read_parquet(master_p)
    meta = pd.read_parquet(meta_p)
    prof_p = store.cache / "profiles_supplement.parquet"
    bse_p = store.cache / "bse_list.parquet"
    profiles = pd.read_parquet(prof_p)
    bse_list = pd.read_parquet(bse_p)
    for p in (master_p, meta_p, prof_p, bse_p):
        store.used.add(p)
    master["code"] = master["code"].astype(str).str.zfill(6)
    meta["code"] = meta["code"].astype(str).str.zfill(6)
    profiles["code"] = profiles["code"].astype(str).str.zfill(6)
    bse_list["code"] = bse_list["code"].astype(str).str.zfill(6)
    master["csrc"] = master["csrc"].fillna("")
    main = master.merge(meta[["code", "last", "ipo"]], on="code", how="left")
    main["last"] = pd.to_datetime(main["last"], errors="coerce")
    main["ipo"] = pd.to_datetime(main["ipo"], errors="coerce")
    active_flag = (main["last"] >= cut) & (main["ipo"] <= cut)
    old_active = set(main.loc[active_flag, "code"])
    main = main[active_flag].copy()
    main["list_date"] = main["ipo"]
    main["market"] = main["code"].map(market_of)
    main["universe_src"] = "master"
    main = main[["code", "name", "sector", "market", "list_date", "csrc", "universe_src"]]

    # ---- same-level name / industry repair ------------------------------------------------
    # master has ~150 rows with blank name and sector='未分类'.  Names come from the Eastmoney
    # GINCOME snapshot (SECURITY_NAME_ABBR), industry ONLY from the same EM2016 taxonomy in the
    # F10 profile (second level, exactly master.sector's level).  Do NOT use the newer f100
    # labels here: they use a different granularity.  Anything not credibly mapped stays 未分类.
    profiles["em2016"] = profiles["em2016"].replace({"": np.nan, "None": np.nan}).fillna(profiles.get("EM2016", pd.Series([np.nan] * len(profiles))).str.split("-").str[1])
    psec = profiles.dropna(subset=["em2016"]).set_index("code")["em2016"].to_dict()
    pname = profiles.dropna(subset=["SECURITY_NAME_ABBR"]).set_index("code")["SECURITY_NAME_ABBR"].to_dict()
    api_name = {}
    for cp in sorted(store.cache.glob("GINCOME_*.parquet")):
        zz = pd.read_parquet(cp, columns=["SECUCODE", "SECURITY_NAME_ABBR"])
        for sc, nm in zip(zz["SECUCODE"].astype(str), zz["SECURITY_NAME_ABBR"]):
            if pd.notna(nm) and str(nm).strip() not in ("", "None", "nan"):
                api_name.setdefault(sc[:6], str(nm))
    blank_name = main["name"].isna() | main["name"].astype(str).str.strip().isin(["", "None", "nan"])
    if blank_name.any():
        main.loc[blank_name, "name"] = main.loc[blank_name, "code"].map(api_name)
        main["name"] = main["name"].fillna(main["code"].map(pname))
    missing_sec = main["sector"].isna() | main["sector"].astype(str).str.strip().isin(["", "未分类", "None", "nan"])
    if missing_sec.any():
        main.loc[missing_sec, "sector"] = main.loc[missing_sec, "code"].map(psec)
    main["sector"] = main["sector"].fillna("未分类")

    # code changes: use the new code as the single security identity; drop the old code row.
    for old, new in cfg.get("alias", {}).items():
        if old not in old_active:
            continue
        main = main[main["code"] != old]
        pr = profiles[profiles["code"] == new]
        if pr.empty:
            raise ValueError("alias target missing in profiles: %s -> %s" % (old, new))
        r = pr.iloc[0]
        s = r.get("em2016")
        newrow = dict(code=new, name=api_name.get(new, r.get("SECURITY_NAME_ABBR")),
                      sector=s if pd.notna(s) and str(s) not in ("", "None") else "未分类",
                      market=market_of(new), list_date=r.get("list_date"), csrc="",
                      universe_src="alias:%s->%s" % (old, new))
        main = pd.concat([main, pd.DataFrame([newrow])], ignore_index=True)

    # BSE: only 920xxx current BSE stocks (exclude 81xxxx 定转, old 83xxxx transferred codes),
    # retain only those listed on/before cutoff. Do not drop by name: missing data != delisted.
    bl = bse_list[bse_list["code"].str.startswith(BSE_PREFIX)].copy()
    bj = bl.merge(profiles[["code", "SECURITY_NAME_ABBR", "em2016", "list_date"]]
                  .rename(columns={"list_date": "profile_list_date"}), on="code", how="left")
    bj["list_date"] = pd.to_datetime(bj.get("profile_list_date"), errors="coerce")
    bj["list_date"] = bj["list_date"].fillna(pd.to_datetime(bj.get("list_date"), errors="coerce"))
    bj = bj[bj["list_date"] <= cut].copy()
    bj["name"] = bj["SECURITY_NAME_ABBR"].fillna(bj["name"])
    # EM2016 only (same taxonomy/level as master); no newer f100 labels (heterogeneous granularity).
    bj["sector"] = bj["em2016"].replace({"": "未分类", "None": "未分类"}).fillna("未分类")
    bj["market"] = "北交所"
    bj["csrc"] = ""
    bj["universe_src"] = "bse"
    bj = bj[["code", "name", "sector", "market", "list_date", "csrc", "universe_src"]]

    u = pd.concat([main, bj], ignore_index=True)
    u["name"] = u["name"].fillna("").astype(str)
    blank_after = u["name"].str.strip().isin(["", "None", "nan"])
    if blank_after.any():
        u.loc[blank_after, "name"] = u.loc[blank_after, "code"].map(api_name)
        u["name"] = u["name"].fillna("")
    u["sector"] = u["sector"].replace({"": "未分类", "None": "未分类"}).fillna("未分类").astype(str)
    u = u.drop_duplicates("code", keep="first").sort_values("code").reset_index(drop=True)
    return u


# ----------------------------------------------------------------------------- computation
def _fmt_dates(s: pd.Series) -> pd.Series:
    return s.dt.strftime("%Y-%m-%d").where(s.notna(), "")


def compute_company(cfg: dict, store: Store, batch: str, bdef: dict, universe: pd.DataFrame) -> pd.DataFrame:
    dates = batch_dates(bdef["report_date"])
    cur, begin, prev, prev_begin = dates["report"], dates["begin"], dates["prev"], dates["prev_begin"]
    cutoff = pd.Timestamp(bdef["cutoff"])
    growth_thr = float(cfg["growth_threshold"])
    labels = {d: quarter_label(d) for d in [cur, begin, prev, prev_begin] if d}
    comp = universe.set_index("code").copy()
    idx = comp.index

    inc_dates = [x for x in [cur, begin, prev, prev_begin] if x]
    cash_dates = [x for x in [cur, begin, prev, prev_begin] if x]

    def _block(kind: str, d: str):
        z = store.table(kind, d)
        z = z.set_index("code").reindex(idx)
        pres = idx.isin(set(store.table(kind, d)["code"]))
        return z, pres

    for d in inc_dates:
        z, pres = _block("GINCOME", d)
        comp[f"rev@{d}"] = pd.to_numeric(z.get("TOTAL_OPERATE_INCOME"), errors="coerce")
        comp[f"cost@{d}"] = pd.to_numeric(z.get("OPERATE_COST"), errors="coerce")
        comp[f"core@{d}"] = pd.to_numeric(z.get("DEDUCT_PARENT_NETPROFIT"), errors="coerce")
        comp[f"np@{d}"] = pd.to_numeric(z.get("PARENT_NETPROFIT"), errors="coerce")
        comp[f"org@{d}"] = z.get("ORG_TYPE")
        comp[f"notice_inc@{d}"] = pd.to_datetime(z.get("NOTICE_DATE"), errors="coerce")
        comp[f"update_inc@{d}"] = pd.to_datetime(z.get("UPDATE_DATE"), errors="coerce")
        comp[f"src_inc@{d}"] = z.get("_src").fillna("")
        comp[f"present_inc@{d}"] = pres
    for d in cash_dates:
        z, pres = _block("GCASHFLOW", d)
        comp[f"cf@{d}"] = pd.to_numeric(z.get("NETCASH_OPERATE"), errors="coerce")
        comp[f"notice_cf@{d}"] = pd.to_datetime(z.get("NOTICE_DATE"), errors="coerce")
        comp[f"update_cf@{d}"] = pd.to_datetime(z.get("UPDATE_DATE"), errors="coerce")
        comp[f"src_cf@{d}"] = z.get("_src").fillna("")
        comp[f"present_cf@{d}"] = pres

    def dec(x, y):
        return comp[x] if y is None else comp[x] - comp[y]

    q_rev = dec(f"rev@{cur}", f"rev@{begin}" if begin else None)
    q_rev_prev = dec(f"rev@{prev}", f"rev@{prev_begin}" if prev_begin else None)
    q_core = dec(f"core@{cur}", f"core@{begin}" if begin else None)
    q_core_prev = dec(f"core@{prev}", f"core@{prev_begin}" if prev_begin else None)
    q_cost = dec(f"cost@{cur}", f"cost@{begin}" if begin else None)
    q_cost_prev = dec(f"cost@{prev}", f"cost@{prev_begin}" if prev_begin else None)

    with np.errstate(divide="ignore", invalid="ignore"):
        sales_yoy = (q_rev / q_rev_prev - 1.0).where(q_rev_prev > 0)
        gross = ((q_rev - q_cost) / q_rev).where(q_rev > 0)
        gross_prev = ((q_rev_prev - q_cost_prev) / q_rev_prev).where(q_rev_prev > 0)
    profit_better = pd.Series(np.where(q_core.notna() & q_core_prev.notna(),
                                       ((q_core > 0) & (q_core > q_core_prev)).astype(float), np.nan), index=idx)
    loss_narrowed = pd.Series(np.where(q_core.notna() & q_core_prev.notna(),
                                       ((q_core <= 0) & (q_core > q_core_prev)).astype(float), np.nan), index=idx)
    both_better = pd.Series(np.where(sales_yoy.notna() & profit_better.notna(),
                                     ((sales_yoy >= growth_thr) & (profit_better == 1)).astype(float), np.nan), index=idx)
    profit_delta = q_core - q_core_prev
    cf_cur, cf_prev = comp[f"cf@{cur}"], comp[f"cf@{prev}"]
    q_cf = dec(f"cf@{cur}", f"cf@{begin}" if begin else None)
    q_cf_prev = dec(f"cf@{prev}", f"cf@{prev_begin}" if prev_begin else None)
    cash_better = pd.Series(np.where(q_cf.notna() & q_cf_prev.notna(), (q_cf > q_cf_prev).astype(float), np.nan), index=idx)
    cash_delta = q_cf - q_cf_prev

    # ---- org type / financial classification
    org = comp[f"org@{cur}"].copy()
    for d in inc_dates[1:]:
        org = org.fillna(comp[f"org@{d}"])
    org = org.fillna("").astype(str).replace("None", "")
    fin_sectors = set(cfg.get("financial_sectors", []))
    is_fin = ((org != "") & (org != "通用")) | comp["sector"].isin(fin_sectors) | comp["csrc"].fillna("").str.startswith("金融业")

    # ---- gross applicability
    gross_applicable = (~is_fin) & q_rev.gt(0) & q_rev_prev.gt(0) & q_cost.notna() & q_cost_prev.notna()
    gross_delta = (gross - gross_prev).where(gross_applicable)
    gross_cost_missing = (~is_fin) & (q_cost.isna() | q_cost_prev.isna())
    gross_rev_bad = (~is_fin) & ((q_rev <= 0) | (q_rev_prev <= 0))
    gross_status = pd.Series("适用", index=idx, dtype=object)
    gross_status[is_fin] = "金融不适用"
    gross_status[gross_cost_missing] = "缺营业成本"
    gross_status[gross_rev_bad & ~gross_cost_missing] = "营收非正"

    cash_available = q_cf.notna() & q_cf_prev.notna()

    # ---- news / revision dates
    notice_cols = [f"notice_inc@{d}" for d in inc_dates] + [f"notice_cf@{d}" for d in cash_dates]
    update_cols = [f"update_inc@{d}" for d in inc_dates] + [f"update_cf@{d}" for d in cash_dates]
    notice_max = comp[notice_cols].max(axis=1)
    updated_max = comp[update_cols].max(axis=1)
    notice_late = (notice_max > cutoff).fillna(False).astype(int)
    updated_after = (updated_max > cutoff).fillna(False).astype(int)
    notice_na = pd.Series(False, index=idx)
    for d in inc_dates:
        notice_na |= comp[f"present_inc@{d}"] & comp[f"notice_inc@{d}"].isna()
    for d in cash_dates:
        notice_na |= comp[f"present_cf@{d}"] & comp[f"notice_cf@{d}"].isna()

    # ---- statuses (all reasons joined with '；'; comparable iff no reason)
    n = len(comp)
    pres_cur = comp[f"present_inc@{cur}"].to_numpy(bool)
    pres_prev = comp[f"present_inc@{prev}"].to_numpy(bool)
    pres_begin = comp[f"present_inc@{begin}"].to_numpy(bool) if begin else np.ones(n, bool)
    pres_prev_begin = comp[f"present_inc@{prev_begin}"].to_numpy(bool) if prev_begin else np.ones(n, bool)
    arr_notice_late = notice_late.to_numpy(bool)
    arr_updated_after = updated_after.to_numpy(bool)
    arr_notice_na = notice_na.to_numpy(bool)
    list_dt = pd.to_datetime(comp["list_date"], errors="coerce")
    arr_listed_after_end = (list_dt > pd.Timestamp(cur)).fillna(False).to_numpy(bool)
    qr = q_rev.to_numpy(float)
    qrp = q_rev_prev.to_numpy(float)
    qc = q_core.to_numpy(float)
    qcp = q_core_prev.to_numpy(float)
    statuses, missing_lists, notes = [], [], []
    cur_label = quarter_label(cur)
    for i in range(n):
        if not pres_cur[i]:
            statuses.append("未披露%s报告(截至截止日)" % cur_label)
            missing_lists.append("")
            notes.append("")
            continue
        rs = []
        if not pres_prev[i]:
            rs.append("缺%s同期利润表" % quarter_label(prev))
        if begin and not pres_begin[i]:
            rs.append("缺%s累计利润表" % quarter_label(begin))
        if prev_begin and not pres_prev_begin[i]:
            rs.append("缺%s累计利润表" % quarter_label(prev_begin))
        if not (np.isfinite(qr[i]) and np.isfinite(qrp[i]) and np.isfinite(qc[i]) and np.isfinite(qcp[i])):
            rs.append("单季营收/扣非缺数")
        elif qrp[i] <= 0:
            rs.append("同期单季营收≤0")
        elif qr[i] <= 0:
            rs.append("单季营收≤0")
        if arr_notice_late[i]:
            rs.append("公告晚于截止日")
        if arr_updated_after[i]:
            rs.append("截止日后更新(修订风险)")
        if arr_notice_na[i]:
            rs.append("公告日期缺失")
        if arr_listed_after_end[i]:
            rs.append("报告期末后上市(新股)")
        statuses.append("；".join(rs) if rs else "可比")
        ml = []
        for d in inc_dates:
            if not comp[f"present_inc@{d}"].iloc[i]:
                ml.append("利润表" + d)
        for d in cash_dates:
            if not comp[f"present_cf@{d}"].iloc[i]:
                ml.append("现金流" + d)
        missing_lists.append(";".join(ml))
        nt = []
        if statuses[-1] == "可比":
            if not cash_available.iloc[i]:
                nt.append("现金流缺数")
            if gross_status.iloc[i] not in ("适用",):
                nt.append("毛利率:" + str(gross_status.iloc[i]))
        notes.append("；".join(nt))

    status = pd.Series(statuses, index=idx)
    is_comp = status.eq("可比")

    # ---- data source string
    src_cols = [f"src_inc@{d}" for d in inc_dates] + [f"src_cf@{d}" for d in cash_dates]
    src = comp[src_cols].fillna("").astype(str)
    srcs = []
    for row in src.itertuples(index=False, name=None):
        s = set()
        for x in row:
            for y in str(x).split(","):
                if y:
                    s.add(y)
        srcs.append("+".join(sorted(s)))
    data_source = pd.Series(srcs, index=idx)

    notice_out = _fmt_dates(comp[f"notice_inc@{cur}"])

    def int_with_nan(s):
        return pd.array([None if pd.isna(v) else int(v) for v in s], dtype="Int64")

    rg = int(cfg.get("round_digits", 6))

    def rnd(s):
        return pd.to_numeric(s, errors="coerce").round(rg)

    out = pd.DataFrame(index=idx)
    out["code"] = idx
    out["name"] = comp["name"].fillna("").astype(str)
    out["sector"] = comp["sector"].fillna("未分类").astype(str)
    out["notice"] = notice_out.fillna("").astype(str)
    out["sales_yoy"] = rnd(sales_yoy)
    out["profit_better"] = int_with_nan(profit_better)
    out["gross_delta"] = rnd(gross_delta)
    out["core"] = rnd(q_core / 1e8)
    out["revenue"] = rnd(q_rev / 1e8)
    out["cash_better"] = int_with_nan(cash_better)
    out["status"] = status.astype(str)
    # extras
    out["market"] = comp["market"].astype(str)
    out["org_type"] = org
    out["financial"] = is_fin.astype(int).to_numpy()
    out["gross_applicable"] = gross_applicable.astype(int).to_numpy()
    out["gross_status"] = gross_status.astype(str).to_numpy()
    out["revenue_prev"] = rnd(q_rev_prev / 1e8)
    out["core_prev"] = rnd(q_core_prev / 1e8)
    out["profit_delta"] = rnd(profit_delta / 1e8)
    out["loss_narrowed"] = int_with_nan(loss_narrowed)
    out["gross"] = rnd(gross)
    out["gross_prev"] = rnd(gross_prev)
    out["cash_q"] = rnd(q_cf / 1e8)
    out["cash_q_prev"] = rnd(q_cf_prev / 1e8)
    out["cash_ytd"] = rnd(cf_cur / 1e8)
    out["cash_ytd_prev"] = rnd(cf_prev / 1e8)
    out["cash_delta"] = rnd(cash_delta / 1e8)
    out["both_better"] = int_with_nan(both_better)
    out["notice_max"] = _fmt_dates(notice_max).to_numpy()
    out["updated_max"] = _fmt_dates(updated_max).to_numpy()
    out["notice_late"] = notice_late.astype(int).to_numpy()
    out["updated_after_cutoff"] = updated_after.astype(int).to_numpy()
    out["cash_available"] = cash_available.astype(int).to_numpy()
    out["list_date"] = _fmt_dates(pd.to_datetime(comp["list_date"], errors="coerce")).to_numpy()
    out["listed_by_report_end"] = (pd.to_datetime(comp["list_date"], errors="coerce") <= pd.Timestamp(cur)).astype(int).to_numpy()
    out["data_source"] = data_source.to_numpy()
    out["missing_inputs"] = missing_lists
    out["notes"] = notes
    out = out.reset_index(drop=True)
    return out


# ----------------------------------------------------------------------------- aggregation
def _core_metrics(g: pd.DataFrame, growth_thr: float) -> dict:
    n = len(g)
    if n == 0:
        return dict(n=0, sales_median=np.nan, growth_share=np.nan, profit_share=np.nan,
                    both_share=np.nan, gross_n=0, gross_share=np.nan, cash_n=0, cash_share=np.nan,
                    breadth_score=np.nan)
    sy = pd.to_numeric(g["sales_yoy"], errors="coerce")
    pb = pd.to_numeric(g["profit_better"], errors="coerce")
    gd = pd.to_numeric(g["gross_delta"], errors="coerce")
    cb = pd.to_numeric(g["cash_better"], errors="coerce")
    ga = pd.to_numeric(g.get("gross_applicable", pd.Series(0, index=g.index)), errors="coerce").fillna(0).eq(1)
    gm = ga & gd.notna()
    cm = cb.notna()
    res = dict(n=int(n),
               sales_median=float(sy.median()) if sy.notna().any() else np.nan,
               growth_share=float((sy >= growth_thr).sum()) / n if sy.notna().all() else float((sy >= growth_thr).sum()) / max(sy.notna().sum(), 1),
               profit_share=float(pb.eq(1).sum()) / max(pb.notna().sum(), 1),
               both_share=float(((sy >= growth_thr) & pb.eq(1)).sum()) / n,
               gross_n=int(gm.sum()),
               gross_share=float((gd[gm] > 0).sum()) / int(gm.sum()) if gm.any() else np.nan,
               cash_n=int(cm.sum()),
               cash_share=float(cb[cm].eq(1).sum()) / int(cm.sum()) if cm.any() else np.nan)
    vals = [res["growth_share"], res["profit_share"]]
    if res["gross_n"] > 0:
        vals.append(res["gross_share"])
    if res["cash_n"] > 0:
        vals.append(res["cash_share"])
    res["breadth_score"] = float(np.mean(vals)) if all(pd.notna(v) for v in vals) and n > 0 else np.nan
    return res


def aggregate_industry(cfg: dict, comp: pd.DataFrame, universe: pd.DataFrame, batch: str,
                       q3_like: bool) -> pd.DataFrame:
    rg = int(cfg.get("round_digits", 6))
    thr = float(cfg["growth_threshold"])
    small_n = int(cfg["small_sample_n"])
    fin_sectors = set(cfg.get("financial_sectors", []))
    all_sectors = sorted(set(universe["sector"].dropna().astype(str)))
    c = comp[comp["status"].eq("可比")].copy()
    rows = []
    for sec in all_sectors:
        g = c[c["sector"] == sec]
        if g.empty:
            continue
        m = _core_metrics(g, thr)
        tot = int((universe["sector"] == sec).sum())
        fin_n = int(g["financial"].sum())
        r = dict(sector=sec, n=m["n"],
                 sales_median=m["sales_median"], growth_share=m["growth_share"],
                 profit_share=m["profit_share"], gross_share=m["gross_share"],
                 both_share=m["both_share"], cash_share=m["cash_share"],
                 gross_n=m["gross_n"], cash_n=m["cash_n"],
                 n_universe=tot, coverage=(m["n"] / tot if tot else np.nan),
                 financial_n=fin_n,
                 is_financial_sector=int(sec in fin_sectors or (m["n"] > 0 and fin_n == m["n"])),
                 small_sample=int(m["n"] < small_n),
                 breadth_score=m["breadth_score"])
        rows.append(r)
    if not rows:
        return pd.DataFrame(columns=REQUIRED_INDUSTRY + ["gross_n", "cash_n", "n_universe", "coverage",
                                                         "financial_n", "is_financial_sector", "small_sample",
                                                         "breadth_score", "breadth_rank", "fin_breadth_rank"])
    ind = pd.DataFrame(rows)
    # ranks only for adequate sample sizes; non-financial and financial ranked separately
    ind["breadth_rank"] = pd.NA
    ind["fin_breadth_rank"] = pd.NA
    elig_nonfin = (ind["n"] >= small_n) & (ind["is_financial_sector"] == 0)
    if elig_nonfin.any():
        order = ind.loc[elig_nonfin].sort_values(["breadth_score", "n"], ascending=[False, False]).index
        ind.loc[order, "breadth_rank"] = range(1, len(order) + 1)
    elig_fin = (ind["n"] >= small_n) & (ind["is_financial_sector"] == 1)
    if elig_fin.any():
        order = ind.loc[elig_fin].sort_values(["breadth_score", "n"], ascending=[False, False]).index
        ind.loc[order, "fin_breadth_rank"] = range(1, len(order) + 1)
    ind["_grp"] = np.where(ind["small_sample"].fillna(1) == 1, 2, np.where(ind["is_financial_sector"] == 1, 1, 0))
    ind["_score"] = ind["breadth_score"].fillna(-1)
    ind = ind.sort_values(["_grp", "_score", "n", "sector"], ascending=[True, False, False, True]).drop(columns=["_grp", "_score"])
    # rounding numeric output columns (keep counts ints)
    for col in ["sales_median", "growth_share", "profit_share", "gross_share", "both_share", "cash_share",
                "coverage", "breadth_score"]:
        ind[col] = pd.to_numeric(ind[col], errors="coerce").round(rg)
    ind["gross_n"] = ind["gross_n"].astype(int)
    ind["cash_n"] = ind["cash_n"].astype(int)

    # ---- same-sample QoQ (only where config says a previous batch exists; normally 2026Q3 vs 2026Q2)
    prev_batch = cfg.get("qoq_previous", {}).get(batch)
    for col in ["same_n", "q2_same_sales_median", "q2_same_growth_share", "q2_same_profit_share",
                "q2_same_gross_share", "q2_same_both_share", "q2_same_cash_share",
                "d_sales_median", "d_growth_share", "d_profit_share", "d_gross_share",
                "d_both_share", "d_cash_share", "qoq_note"]:
        ind[col] = pd.Series([pd.NA] * len(ind), index=ind.index, dtype="object")
    if prev_batch:
        prev_comp_path = OUTPUT_ROOT / prev_batch / "公司.csv"
        prev_ind_path = OUTPUT_ROOT / prev_batch / "行业.csv"
        if prev_comp_path.exists() and prev_ind_path.exists():
            pc = pd.read_csv(prev_comp_path, dtype={"code": str}, keep_default_na=True)
            pc = pc[pc["status"].eq("可比")]
            cc = c[["code", "sector", "sales_yoy", "profit_better", "gross_delta", "gross_applicable", "cash_better"]].copy()
            pp = pc[["code", "sector", "sales_yoy", "profit_better", "gross_delta", "gross_applicable", "cash_better"]].copy()
            both = cc.merge(pp, on="code", suffixes=("_q3", "_q2"))
            # sector from q3 table (same taxonomies snapshot)
            for i, sec in enumerate(ind["sector"]):
                g = both[both["sector_q3"] == sec] if "sector_q3" in both.columns else both.iloc[0:0]
                if g.empty:
                    ind.at[ind.index[i], "same_n"] = 0
                    ind.at[ind.index[i], "qoq_note"] = "无两期同样本"
                    continue
                g3 = pd.DataFrame({"sales_yoy": g["sales_yoy_q3"], "profit_better": g["profit_better_q3"],
                                   "gross_delta": g["gross_delta_q3"], "gross_applicable": g["gross_applicable_q3"],
                                   "cash_better": g["cash_better_q3"]})
                g2 = pd.DataFrame({"sales_yoy": g["sales_yoy_q2"], "profit_better": g["profit_better_q2"],
                                   "gross_delta": g["gross_delta_q2"], "gross_applicable": g["gross_applicable_q2"],
                                   "cash_better": g["cash_better_q2"]})
                m3 = _core_metrics(g3, thr)
                m2 = _core_metrics(g2, thr)
                sn = int(len(g))
                idx = ind.index[i]
                ind.at[idx, "same_n"] = sn
                ind.at[idx, "q2_same_sales_median"] = round(m2["sales_median"], rg) if pd.notna(m2["sales_median"]) else pd.NA
                ind.at[idx, "q2_same_growth_share"] = round(m2["growth_share"], rg)
                ind.at[idx, "q2_same_profit_share"] = round(m2["profit_share"], rg)
                ind.at[idx, "q2_same_gross_share"] = round(m2["gross_share"], rg) if pd.notna(m2["gross_share"]) else pd.NA
                ind.at[idx, "q2_same_both_share"] = round(m2["both_share"], rg)
                ind.at[idx, "q2_same_cash_share"] = round(m2["cash_share"], rg) if pd.notna(m2["cash_share"]) else pd.NA
                ind.at[idx, "d_sales_median"] = round(m3["sales_median"] - m2["sales_median"], rg)
                ind.at[idx, "d_growth_share"] = round(m3["growth_share"] - m2["growth_share"], rg)
                ind.at[idx, "d_profit_share"] = round(m3["profit_share"] - m2["profit_share"], rg)
                ind.at[idx, "d_gross_share"] = round(m3["gross_share"] - m2["gross_share"], rg) if pd.notna(m3["gross_share"]) and pd.notna(m2["gross_share"]) else pd.NA
                ind.at[idx, "d_both_share"] = round(m3["both_share"] - m2["both_share"], rg)
                ind.at[idx, "d_cash_share"] = round(m3["cash_share"] - m2["cash_share"], rg) if pd.notna(m3["cash_share"]) and pd.notna(m2["cash_share"]) else pd.NA
                if sn < small_n:
                    note = "样本小(n=%d)，仅提示" % sn
                elif sn < 3 * small_n:
                    note = "样本较小(n=%d)，谨慎" % sn
                else:
                    note = ""
                ind.at[idx, "qoq_note"] = note
        else:
            ind["qoq_note"] = "缺上期批次输出，未做环比"
    return ind.reset_index(drop=True)


# ----------------------------------------------------------------------------- writing / protection
def _write_csv(df: pd.DataFrame, path: Path, required: list[str] | None = None):
    """UTF-8 BOM CSV; missing values stay truly empty; the 6-digit code is quoted."""
    if required:
        miss = [c for c in required if c not in df.columns]
        if miss:
            raise ValueError("required columns missing: %s" % miss)
    # QUOTE_MINIMAL keeps missing cells empty (not ""), convert nullable ints to objects so they
    # remain integers (not 1.0) in text. The code column is quoted afterwards to keep leading zeros.
    out = df.copy()
    for col in out.columns:
        if str(out[col].dtype) == "Int64":
            out[col] = out[col].astype(object).where(out[col].notna(), None)
    out.to_csv(path, index=False, encoding="utf-8-sig", quoting=csv.QUOTE_MINIMAL,
               lineterminator="\n", na_rep="")
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    fixed = [lines[0]] if lines else []
    for line in lines[1:]:
        m = re.match(r"^(\d{6}),", line)
        if m:
            line = '"%s",' % m.group(1) + line[m.end():]
        fixed.append(line)
    path.write_text("\n".join(fixed) + ("\n" if fixed else ""), encoding="utf-8-sig")


def _stats(comp: pd.DataFrame, ind: pd.DataFrame, universe: pd.DataFrame, batch: str, bdef: dict) -> dict:
    st = comp["status"].astype(str)
    comp_mask = st.eq("可比")
    out = dict(
        batch=batch, report_date=bdef["report_date"], cutoff=bdef["cutoff"],
        universe=int(len(comp)),
        universe_main=int(comp["market"].ne("北交所").sum()),
        universe_bse=int(comp["market"].eq("北交所").sum()),
        reported_current=int(comp["notice"].fillna("").ne("").sum()),
        comparable=int(comp_mask.sum()),
        coverage=round(float(comp_mask.mean()), 6) if len(comp) else None,
        bse_comparable=int((comp_mask & comp["market"].eq("北交所")).sum()),
        main_comparable=int((comp_mask & comp["market"].ne("北交所")).sum()),
        listed_after_report_end=int((pd.to_datetime(comp["list_date"], errors="coerce") > pd.Timestamp(bdef["report_date"])).sum()),
        notice_late=int(comp["notice_late"].sum()),
        updated_after_cutoff=int(comp["updated_after_cutoff"].sum()),
        gross_applicable=int(comp["gross_applicable"].sum()),
        cash_available=int(comp["cash_available"].sum()),
        industries_total=int(ind["sector"].nunique()) if not ind.empty else 0,
        industries_reported=int(len(ind)),
        industries_adequate_n=int((ind["n"] >= 10).sum()) if not ind.empty else 0,
    )
    # non-comparable reasons grouped
    reasons = st[~comp_mask].value_counts()
    out["noncomparable_status"] = {str(k): int(v) for k, v in reasons.items()}
    out["markets"] = {str(k): int(v) for k, v in comp["market"].value_counts().items()}
    out["financial_companies"] = int(comp["financial"].sum())
    out["financial_comparable"] = int((comp_mask & comp["financial"].eq(1)).sum())
    return out


def _readme_batch(st: dict, ind: pd.DataFrame, comp: pd.DataFrame, batch: str) -> str:
    s = st
    lines = []
    lines.append("# %s 行业宽度扫描说明" % batch)
    lines.append("")
    lines.append("- 报告期：%s；信息截止日：%s；字段口径见代码目录的 README.md。" % (s["report_date"], s["cutoff"]))
    lines.append("- 候选上市池（按信息截止日已上市）：%d 家（沪深 %d，北交所 %d）；status=可比 %d 家；覆盖率 %.2f%%。" %
                 (s["universe"], s["universe_main"], s["universe_bse"], s["comparable"], 100 * s["coverage"]))
    lines.append("- 其中报告期末之后、信息截止日之前新上市 %d 家（`listed_by_report_end=0`），主口径已标为不可比并剔除行业分母。" % s.get("listed_after_report_end", 0))
    lines.append("- 其中北交所可比 %d 家。当前期公告晚于截止日 %d 家；任一输入 UPDATE_DATE 晚于截止日 %d 家（剔除主口径）。" %
                 (s["bse_comparable"], s["notice_late"], s["updated_after_cutoff"]))
    lines.append("- 公司.csv：%d 行；行业.csv：%d 行（有可比样本的行业）。" % (len(comp), len(ind)))
    lines.append("")
    lines.append("## 不可比原因（公司数）")
    lines.append("")
    lines.append("| status | 公司数 |")
    lines.append("|---|---:|")
    for k, v in sorted(s["noncomparable_status"].items(), key=lambda kv: -kv[1])[:12]:
        lines.append("| %s | %d |" % (k.replace("|", "/"), v))
    lines.append("")
    lines.append("## 广度靠前非金融行业（n≥10；breadth_score = growth/profit 与可用 gross/cash_share 的等权均值，不重复计入 both_share，仅作排序，不是收益预测）")
    lines.append("")
    top = ind[ind["breadth_rank"].notna()].head(15)
    lines.append("| 排名 | 行业 | n | 营收同比中位数 | ≥15%占比 | 扣非改善占比 | 毛利率提升占比 | 双改善占比 | 现金流改善占比 | 综合分 |")
    lines.append("|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for _, r in top.iterrows():
        def p(x):
            return "" if pd.isna(x) else "%.1f%%" % (100 * x)
        lines.append("| %d | %s | %d | %s | %s | %s | %s | %s | %s | %s |" % (
            int(r["breadth_rank"]), r["sector"], int(r["n"]), p(r["sales_median"]), p(r["growth_share"]),
            p(r["profit_share"]), p(r["gross_share"]), p(r["both_share"]), p(r["cash_share"]),
            "" if pd.isna(r["breadth_score"]) else "%.3f" % r["breadth_score"]))
    lines.append("")
    fin_top = ind[ind["fin_breadth_rank"].notna()] if "fin_breadth_rank" in ind.columns else ind.iloc[0:0]
    if not fin_top.empty:
        lines.append("## 金融行业单列排名（n≥10；无毛利率项，单独排序不与非金融混排）")
        lines.append("")
        lines.append("| 金融排名 | 行业 | n | 营收同比中位数 | ≥15%占比 | 扣非改善占比 | 双改善占比 | 现金流改善占比 | 综合分 |")
        lines.append("|---:|---|---:|---:|---:|---:|---:|---:|---:|")
        for _, r in fin_top.sort_values("fin_breadth_rank").iterrows():
            def pf(x):
                return "" if pd.isna(x) else "%.1f%%" % (100 * x)
            lines.append("| %d | %s | %d | %s | %s | %s | %s | %s | %s |" % (
                int(r["fin_breadth_rank"]), r["sector"], int(r["n"]), pf(r["sales_median"]), pf(r["growth_share"]),
                pf(r["profit_share"]), pf(r["both_share"]), pf(r["cash_share"]),
                "" if pd.isna(r["breadth_score"]) else "%.3f" % r["breadth_score"]))
        lines.append("")
    if "same_n" in ind.columns and ind["same_n"].notna().any():
        lines.append("## 同样本环比（Q3 对 Q2；只取两期 status=可比 的交集）")
        lines.append("")
        lines.append("same_n<10 的行业已标“样本小，仅提示”，不得外推。")
        lines.append("")
        cols = ["sector", "same_n", "q2_same_growth_share", "d_growth_share", "q2_same_profit_share", "d_profit_share",
                "q2_same_both_share", "d_both_share", "d_gross_share", "d_cash_share", "qoq_note"]
        lines.append("| " + " | ".join(cols) + " |")
        lines.append("|" + "|".join(["---"] * len(cols)) + "|")
        zz = ind[pd.to_numeric(ind["same_n"], errors="coerce") >= 10].sort_values("d_both_share", ascending=False)
        for _, r in zz.head(12).iterrows():
            vals = []
            for c in cols:
                v = r[c]
                if c in ("sector", "qoq_note"):
                    vals.append("" if pd.isna(v) else str(v))
                elif c == "same_n":
                    vals.append("" if pd.isna(v) else str(int(v)))
                else:
                    vals.append("" if pd.isna(v) else "%.1f%%" % (100 * v))
            lines.append("| " + " | ".join(vals) + " |")
        lines.append("")
        small_qoq = int((pd.to_numeric(ind["same_n"], errors="coerce") < 10).sum())
        if small_qoq:
            lines.append("另有 %d 个行业同样本 <10（qoq_note 已标“样本小，仅提示”），未列入上表。" % small_qoq)
            lines.append("")
    lines.append("## 文件")
    lines.append("")
    lines.append("- `公司.csv`：字段与口径见代码目录的 README.md；status 非“可比”的仍有参考数值时保留，但不进入行业聚合。")
    lines.append("- `行业.csv`：n 为 status=可比 的公司数；gross_share 分母 gross_n，cash_share 分母 cash_n；金融毛利率留空。")
    lines.append("- `manifest.json`：输入/输出 sha256、运行时间、覆盖统计。")
    lines.append("")
    lines.append("> 自动提示：行业分类为最新快照（EM2016）回填，不是历史时点分类；st=可比 已剔除公告晚/截止日后更新样本。")
    return "\n".join(lines) + "\n"


def _fingerprint(cfg: dict, store: Store, batches: list[str], batch_meta: dict) -> dict:
    inputs = []
    for p in sorted(store.used, key=lambda x: str(x)):
        shown = str(p)
        for root in (OUTPUT_ROOT, DATA_ROOT, HERE):
            try:
                shown = str(p.relative_to(root));break
            except ValueError:
                continue
        inputs.append(dict(path=shown, sha256=sha256_file(p), bytes=p.stat().st_size))
    cfg_text = json.dumps(cfg, ensure_ascii=False, sort_keys=True)
    payload = dict(code_version=CODE_VERSION, code_sha256=sha256_file(Path(__file__)),
                   config=cfg, config_sha256=sha256_text(cfg_text),
                   batches=batches, inputs=inputs, batch_meta=batch_meta)
    fp = sha256_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))
    payload["fingerprint"] = fp
    return payload


def run(cfg: dict, quarters: list[str] | None, replace: bool = False, config_path: Path | None = None) -> int:
    store = Store(cfg)
    all_batches = list(cfg["batches"].keys())
    chosen = quarters or all_batches
    for q in chosen:
        if q not in cfg["batches"]:
            raise SystemExit("未知批次 %s；config.batches=%s" % (q, all_batches))
    # Load/build in memory first so a failure does not modify any batch directory.
    prepared = {}
    for q in chosen:
        bdef = cfg["batches"][q]
        u = build_universe(cfg, store, bdef["cutoff"])
        comp = compute_company(cfg, store, q, bdef, u)
        ind = None
        prepared[q] = dict(universe=u, comp=comp, bdef=bdef)
    # For QoQ the previous batch's CSV must already exist on disk.  If it is part of this run,
    # write it first in natural order (2026Q2 before 2026Q3).
    chosen_sorted = sorted(chosen)
    for q in chosen_sorted:
        p = prepared[q]
        # try to aggregate; qoq reads previous batch 公司.csv if available.
        for attempt in range(2):
            p["ind"] = aggregate_industry(cfg, p["comp"], p["universe"], q, q.endswith("Q3"))
            prev = cfg.get("qoq_previous", {}).get(q)
            if prev and not (OUTPUT_ROOT / prev / "公司.csv").exists() and prev in chosen and attempt == 0:
                # write previous batch first (out of order above); simplest: do nothing, second attempt after prev written below
                break
        p["stats"] = _stats(p["comp"], p["ind"], p["universe"], q, p["bdef"])

    # write batches in ascending order, then redo aggregation for batches depending on them if needed
    for q in chosen_sorted:
        p = prepared[q]
        target = OUTPUT_ROOT / q
        meta_payload = _fingerprint(cfg, store, [q], p["bdef"])
        existing = None
        if (target / "manifest.json").exists():
            try:
                existing = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
            except Exception:
                existing = None
        same = bool(existing and existing.get("fingerprint") == meta_payload["fingerprint"])
        outputs = [target / "公司.csv", target / "行业.csv"]
        if same and all(x.exists() for x in outputs):
            print("%s unchanged (fingerprint %s...)" % (q, meta_payload["fingerprint"][:12]), flush=True)
            continue
        if target.exists() and any(target.iterdir()) and not replace and not same:
            raise SystemExit("REFUSE: %s 已存在且输入/代码指纹不同。确认后用 --replace（旧目录将归档到 _archive/）。" % q)
        # (re)aggregate now: previous batch file may have just been written
        p["ind"] = aggregate_industry(cfg, p["comp"], p["universe"], q, q.endswith("Q3"))
        p["stats"] = _stats(p["comp"], p["ind"], p["universe"], q, p["bdef"])
        stage = OUTPUT_ROOT / ("_staging_%s_%d" % (q, os.getpid()))
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir(parents=True)
        try:
            _write_csv(p["comp"], stage / "公司.csv", REQUIRED_COMPANY)
            _write_csv(p["ind"], stage / "行业.csv", REQUIRED_INDUSTRY)
            (stage / "说明.md").write_text(_readme_batch(p["stats"], p["ind"], p["comp"], q), encoding="utf-8")
            # manifest with output hashes
            out_files = {}
            for fn in ("公司.csv", "行业.csv", "说明.md"):
                fp = stage / fn
                out_files[fn] = dict(sha256=sha256_file(fp), bytes=fp.stat().st_size)
            manifest = {
                "batch": q, "report_date": p["bdef"]["report_date"], "cutoff": p["bdef"]["cutoff"],
                "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                "code_version": CODE_VERSION, "fingerprint": meta_payload["fingerprint"],
                "code_sha256": meta_payload["code_sha256"], "config_sha256": meta_payload["config_sha256"],
                "inputs": meta_payload["inputs"], "outputs": out_files, "stats": p["stats"],
                "notes": [
                    "status=可比: single-quarter sales_yoy & core amount comparisons computable, all used reports notice<=cutoff, no used input UPDATE_DATE>cutoff.",
                    "gross/cash missing do not change status; use gross_n/cash_n denominators.",
                    "industry mapping is the latest EM2016 snapshot, not point-in-time; see README.md.",
                ],
            }
            (stage / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            # archive existing batch when replacing
            if target.exists():
                arch = OUTPUT_ROOT / "_archive" / ("%s__%s" % (q, dt.datetime.now().strftime("%Y%m%d_%H%M%S")))
                arch.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(target), str(arch))
                print("archived old batch ->", arch, flush=True)
            os.replace(str(stage), str(target))
            print("wrote %s: companies=%d industries=%d comparable=%d coverage=%.2f%%" % (
                q, len(p["comp"]), len(p["ind"]), p["stats"]["comparable"], 100 * p["stats"]["coverage"]), flush=True)
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
    return 0


# ----------------------------------------------------------------------------- verify
def verify(cfg: dict) -> int:
    ok = True
    for q, bdef in cfg["batches"].items():
        d = OUTPUT_ROOT / q
        mpath = d / "manifest.json"
        if not mpath.exists():
            print("VERIFY FAIL %s: no manifest" % q)
            ok = False
            continue
        m = json.loads(mpath.read_text(encoding="utf-8"))
        for fn, info in m.get("outputs", {}).items():
            p = d / fn
            if not p.exists() or sha256_file(p) != info["sha256"]:
                print("VERIFY FAIL %s: output hash mismatch %s" % (q, fn)); ok = False
        comp = pd.read_csv(d / "公司.csv", dtype={"code": str}, keep_default_na=True)
        ind = pd.read_csv(d / "行业.csv", keep_default_na=True)
        for c in REQUIRED_COMPANY:
            if c not in comp.columns:
                print("VERIFY FAIL %s: 公司.csv missing %s" % (q, c)); ok = False
        for c in REQUIRED_INDUSTRY:
            if c not in ind.columns:
                print("VERIFY FAIL %s: 行业.csv missing %s" % (q, c)); ok = False
        bad_code = comp[~comp["code"].astype(str).str.fullmatch(r"\d{6}")]
        if len(bad_code):
            print("VERIFY FAIL %s: code not 6-digit (%d)" % (q, len(bad_code))); ok = False
        if comp["code"].duplicated().any():
            print("VERIFY FAIL %s: duplicate code" % q); ok = False
        for col in ("profit_better", "cash_better"):
            vals = set(comp[col].dropna().astype(float).unique().tolist())
            if not vals <= {0.0, 1.0}:
                print("VERIFY FAIL %s: %s not 0/1: %s" % (q, col, vals)); ok = False
        # status integrity: comparable iff flag set; industry n equals count
        n_c = int(comp["status"].eq("可比").sum())
        if n_c != int(m["stats"]["comparable"]):
            print("VERIFY FAIL %s: comparable count mismatch" % q); ok = False
        if int(ind["n"].sum()) != n_c:
            print("VERIFY FAIL %s: industry n sum %d != comparable %d" % (q, int(ind["n"].sum()), n_c)); ok = False
        enc = (d / "公司.csv").read_bytes()[:3] == b"\xef\xbb\xbf" and (d / "行业.csv").read_bytes()[:3] == b"\xef\xbb\xbf"
        if not enc:
            print("VERIFY FAIL %s: CSV missing UTF-8 BOM" % q); ok = False
        # value sanity: no comparable row with missing key growth metric; no non-comparable included in aggregates
        c2 = comp[comp["status"].eq("可比")]
        for col in ("sales_yoy", "profit_better", "revenue", "core"):
            if c2[col].isna().any():
                print("VERIFY FAIL %s: comparable rows have missing %s" % (q, col)); ok = False
        if (c2["revenue"] <= 0).any():
            print("VERIFY FAIL %s: non-positive revenue among comparable" % q); ok = False
        if comp["name"].isna().any() or comp["name"].astype(str).str.strip().eq("").any():
            print("VERIFY FAIL %s: blank company names (%d)" % (q, int(comp["name"].isna().sum() + comp["name"].astype(str).str.strip().eq("").sum()))); ok = False
        if len(comp) != m["stats"]["universe"]:
            print("VERIFY FAIL %s: universe row count mismatch" % q); ok = False
        print("VERIFY %s: rows=%d comparable=%d industries=%d late=%d updated=%d" % (
            q, len(comp), n_c, len(ind), int(comp.get("notice_late", pd.Series(0)).sum()),
            int(comp.get("updated_after_cutoff", pd.Series(0)).sum())), "OK" if ok else "")
    print("VERIFY", "PASS" if ok else "FAIL")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default=str(CONFIG_PATH))
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--quarters", nargs="*", default=None)
    r.add_argument("--replace", action="store_true")
    v = sub.add_parser("verify")
    a = ap.parse_args(argv)
    cfg = load_config(Path(a.config))
    if a.cmd == "run":
        return run(cfg, a.quarters, replace=a.replace, config_path=Path(a.config))
    if a.cmd == "verify":
        return verify(cfg)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
