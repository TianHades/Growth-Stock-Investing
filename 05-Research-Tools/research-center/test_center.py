"""投研中心公开版冒烟测试：只使用标准库，所有运行产物都在临时目录。"""
from __future__ import annotations

import copy
import csv
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import closing

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
DEMO = ROOT / "examples" / "demo_pack.json"
sys.path.insert(0, str(ROOT))
import ledger  # noqa: E402  只用于纯校验和摘要，不打开默认数据库


class CenterSmokeTest(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="research-center-test-")
        self.addCleanup(tmp.cleanup)
        self.scratch = Path(tmp.name)
        self.home = self._new_home("home")

    def _new_home(self, name):
        home = self.scratch / name
        home.mkdir()
        # BASE 指向临时 home；导出仍能读到只读的界面模板。
        shutil.copyfile(ROOT / "界面.template", home / "界面.template")
        return home

    def _env(self, home):
        env = os.environ.copy()
        env["RESEARCH_CENTER_HOME"] = str(home)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        return env

    def _run(self, *args, home=None, check=True):
        home = home or self.home
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ROOT / "center.py"), *map(str, args)],
            cwd=str(home), env=self._env(home), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", timeout=45,
        )
        if check and proc.returncode != 0:
            self.fail(f"center.py {' '.join(map(str, args))} 失败：{proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return proc

    def _run_python(self, code, home=None, check=True):
        home = home or self.home
        bootstrap = f"import sys\nsys.path.insert(0, {json.dumps(str(ROOT))})\n"
        proc = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c", bootstrap + code],
            cwd=str(home), env=self._env(home), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", timeout=45,
        )
        if check and proc.returncode != 0:
            self.fail(f"内置脚本失败：{proc.returncode}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return proc

    def _db(self, home=None):
        return sqlite3.connect(str((home or self.home) / "资料库" / "投研.sqlite3"))

    def _counts(self, home=None):
        with closing(self._db(home)) as db:
            return tuple(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("event", "blob", "source"))

    def _events(self, home=None):
        with closing(self._db(home)) as db:
            rows = db.execute("SELECT uid,logged,body FROM event ORDER BY seq").fetchall()
        return [dict(json.loads(body), id=uid, logged=logged) for uid, logged, body in rows]

    def _csv(self, path):
        with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_01_init_builds_minimal_append_only_ledger(self):
        proc = self._run("init")
        self.assertIn("新事件 1", proc.stdout)
        self.assertIn("初始备份", proc.stdout)
        self.assertTrue((self.home / "资料库" / "投研.sqlite3").is_file())

        with closing(self._db()) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual({row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'") if not row[0].startswith("sqlite_")}, {"blob", "event", "source"})
            self.assertEqual({row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}, {
                "event_update", "event_delete", "blob_update", "blob_delete", "source_update", "source_delete",
            })
        self.assertEqual(self._counts(), (1, 0, 0))
        events = self._events()
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]["kind"], events[0]["key"]), ("经验", "方法"))
        self.assertIn("通用方法记录", events[0]["summary"])
        self.assertIn("不是投资判断", events[0]["summary"])
        self.assertNotIn("虚构示例研究员", events[0]["author"])
        self.assertTrue((self.home / "投研中心.html").is_file())
        self.assertTrue((self.home / "接续研究.md").is_file())

        again = self._run("init")
        self.assertIn("新事件 0", again.stdout)
        self.assertEqual(self._counts(), (1, 0, 0))
        verify = self._run("verify")
        self.assertIn("完整性通过，事件数 1", verify.stdout)
        queue = self._run("queue")
        self.assertEqual(queue.stdout.strip(), "")

    def test_02_empty_ledger_supports_append_verify_selection_and_export(self):
        empty = self._new_home("empty")
        code = """
import json
import ledger, center
with ledger.open_db(create=True) as db:
    added = ledger.append(db, [])
    checked = ledger.verify(db)
    data = center.selection(db)
    print(json.dumps({"added": added, "checked": checked, "events": len(data["log"])}))
    center.export(data)
"""
        proc = self._run_python(code, home=empty)
        first = json.loads(proc.stdout.splitlines()[0])
        self.assertEqual(first, {"added": 0, "checked": 0, "events": 0})
        self.assertEqual(self._counts(empty), (0, 0, 0))
        out = empty / "导出"
        expected_csv = {"全部历史.csv", "研究池.csv", "核验清单.csv", "模拟目标.csv", "复核与经验.csv", "预测版本.csv", "预测误差.csv", "批次索引.csv", "初选迁移演练.csv"}
        self.assertEqual({p.name for p in out.iterdir()}, expected_csv | {"事件.jsonl"})
        for name in expected_csv:
            self.assertEqual(self._csv(out / name), [], f"空库的 {name} 应只有表头")
        self.assertEqual((out / "事件.jsonl").read_text(encoding="utf-8"), "")
        html = (empty / "投研中心.html").read_text(encoding="utf-8")
        self.assertIn("<title>投研中心 · 只追加研究台账</title>", html)
        self.assertNotIn("/*BUNDLE*/", html)
        self.assertIn('"log":[]', html)
        self.assertIn('"sources":[]', html)
        self.assertIn("事件 0", proc.stdout)
        handoff = (empty / "接续研究.md").read_text(encoding="utf-8")
        self.assertIn("共 0 条事件", handoff)
        self.assertIn("纯基本面投研（不管仓位", handoff)
        self.assertIn("模拟目标合计 0%", handoff)

    def test_03_demo_import_verify_queue_backup_asof_and_exports(self):
        self._run("init")
        proc = self._run("import", DEMO)
        self.assertIn("新增事件", proc.stdout)
        self.assertIn("(6,", proc.stdout)
        self.assertEqual(self._counts(), (7, 1, 1))
        events = self._events()
        self.assertEqual(events[0]["kind"], "经验")
        self.assertEqual(Counter(e["kind"] for e in events), Counter({"经验": 1, "研究池": 1, "产业判断": 1, "预测": 1, "核验任务": 1, "模拟决策": 1, "复核": 1}))
        forecast, review = events[3], events[6]
        self.assertEqual((forecast["kind"], review["kind"]), ("预测", "复核"))
        self.assertEqual(review["target"], forecast["id"])
        self.assertEqual((forecast["base"], forecast["low"], forecast["high"]), (10.0, 9.0, 15.0))
        self.assertTrue(all("虚构示例" in value for item in json.loads(DEMO.read_text(encoding="utf-8"))["items"] for key, value in item.items() if isinstance(value, str) and key not in {"kind", "key", "stage", "unit", "date", "pub", "due", "target"}))

        verify = self._run("verify")
        self.assertIn("完整性通过，事件数 7", verify.stdout)

        # 同一包重放不重复记账，也不覆盖旧事件。
        again = self._run("import", DEMO)
        self.assertIn("(0,", again.stdout)
        self.assertEqual(self._counts(), (7, 1, 1))
        self.assertIn("完整性通过，事件数 7", self._run("verify").stdout)

        queue = self._run("queue").stdout.strip().splitlines()
        pending = [json.loads(line) for line in queue]
        self.assertEqual(len(pending), 4)
        self.assertEqual([e["kind"] for e in pending], ["研究池", "核验任务", "产业判断", "模拟决策"])
        self.assertEqual([e["due"] for e in pending], ["2026-04-30", "2026-04-30", "2026-05-15", "2026-05-20"])
        self.assertNotIn(review["id"], [e["id"] for e in pending])

        backup_dir = self.home / "资料库" / "备份"
        before_backups = sorted(backup_dir.glob("投研_*.sqlite3"))
        self.assertGreaterEqual(len(before_backups), 1)
        backed = Path(self._run("backup").stdout.strip().splitlines()[-1])
        self.assertTrue(backed.is_file())
        self.assertEqual(backed.parent, backup_dir)
        self.assertEqual(len(list(backup_dir.glob("投研_*.sqlite3"))), len(before_backups) + 1)
        with closing(sqlite3.connect(str(backed))) as backup_db:
            self.assertEqual(backup_db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(backup_db.execute("SELECT count(*) FROM event").fetchone()[0], 7)

        built = self._run("build")
        self.assertIn("事件 7", built.stdout)
        self.assertIn("待核 4", built.stdout)
        self.assertIn("公司 1", built.stdout)
        out = self.home / "导出"
        expected = {"全部历史.csv", "研究池.csv", "核验清单.csv", "模拟目标.csv", "复核与经验.csv", "预测版本.csv", "预测误差.csv", "批次索引.csv", "初选迁移演练.csv"}
        self.assertEqual({p.name for p in out.iterdir()}, expected | {"事件.jsonl"})
        self.assertEqual(len(self._csv(out / "全部历史.csv")), 7)
        pool = self._csv(out / "研究池.csv")
        self.assertEqual(len(pool), 1)
        self.assertEqual((pool[0]["key"], pool[0]["stage"]), ("000000", "重点"))
        self.assertIn("虚构示例", pool[0]["name"])
        self.assertEqual(len(self._csv(out / "核验清单.csv")), 4)
        targets = self._csv(out / "模拟目标.csv")
        self.assertEqual(len(targets), 1)
        self.assertEqual((float(targets[0]["amount"]), targets[0]["unit"]), (0.0, "%"))
        self.assertIn("备选方案甲", targets[0]["peer"])
        versions = self._csv(out / "预测版本.csv")
        self.assertEqual(len(versions), 1)
        self.assertEqual((float(versions[0]["amount"]), float(versions[0]["low"]), float(versions[0]["high"]), float(versions[0]["base"])), (12.0, 9.0, 15.0, 10.0))
        self.assertEqual((versions[0]["previous"], versions[0]["change"]), ("", ""))
        scores = self._csv(out / "预测误差.csv")
        self.assertEqual(len(scores), 1)
        score = scores[0]
        self.assertEqual((score["result"], float(score["forecast"]), float(score["actual"])), ("兑现", 12.0, 12.0))
        self.assertEqual((float(score["error"]), float(score["abs_error"])), (0.0, 0.0))
        self.assertEqual((float(score["baseline"]), float(score["base_error"]), int(score["in_range"])), (10.0, 2.0, 1))
        history = [json.loads(line) for line in (out / "事件.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(history), 7)
        for event in history:
            body = {key: event[key] for key in ledger.FIELDS if key in event}
            self.assertEqual(ledger.sha(ledger.canonical(body).encode("utf-8")), event["id"])
        self.assertEqual(len(self._csv(out / "批次索引.csv")), 1)
        self.assertEqual(self._csv(out / "初选迁移演练.csv"), [])

        html = (self.home / "投研中心.html").read_text(encoding="utf-8")
        self.assertIn("<title>投研中心 · 只追加研究台账</title>", html)
        self.assertNotIn("/*BUNDLE*/", html)
        self.assertIn("示例科技（虚构示例）", html)
        self.assertIn("行业:示例行业", html)
        handoff = (self.home / "接续研究.md").read_text(encoding="utf-8")
        self.assertIn("共 7 条事件", handoff)
        self.assertIn("示例科技（虚构示例）", handoff)
        self.assertIn("2026-04-30", handoff)

        # 按资料日回看，生成独立目录，不改当前入口。
        current_html = html
        self._run("asof", "2026-04-30")
        asof = self.home / "回看" / "2026-04-30_资料口径"
        self.assertTrue((asof / "投研中心.html").is_file())
        self.assertTrue((asof / "接续研究.md").is_file())
        self.assertEqual(len(self._csv(asof / "导出" / "全部历史.csv")), 5)
        self.assertEqual(len(self._csv(asof / "导出" / "核验清单.csv")), 5)
        self.assertEqual(len(self._csv(asof / "导出" / "预测误差.csv")), 1)
        self.assertEqual(float(self._csv(asof / "导出" / "预测误差.csv")[0]["forecast"]), 12.0)
        self.assertEqual((self.home / "投研中心.html").read_text(encoding="utf-8"), current_html)

    def test_04_append_only_triggers_reject_update_and_delete(self):
        self._run("init")
        self._run("import", DEMO)
        before = self._counts()
        self.assertEqual(before, (7, 1, 1))
        with closing(self._db()) as db:
            triggers = dict(db.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger'").fetchall())
            self.assertEqual(len(triggers), 6)
            self.assertTrue(all("raise(abort" in sql.lower() and "只追加" in sql for sql in triggers.values()))
            changes = {
                "event": ("body", "'篡改'"),
                "blob": ("raw", "x'00'"),
                "source": ("label", "'篡改'"),
            }
            for table, (column, value) in changes.items():
                for verb, assignment in (("UPDATE", f"{column}={value}"), ("DELETE", "")):
                    sql = f"{verb} {table} SET {assignment} WHERE rowid=(SELECT min(rowid) FROM {table})" if verb == "UPDATE" else f"DELETE FROM {table} WHERE rowid=(SELECT min(rowid) FROM {table})"
                    with self.subTest(table=table, action=verb):
                        with self.assertRaises(sqlite3.IntegrityError) as caught:
                            db.execute(sql)
                        db.rollback()
                        self.assertIn("只追加", str(caught.exception))
        self.assertEqual(self._counts(), before)
        self.assertIn("完整性通过，事件数 7", self._run("verify").stdout)

    def test_05_review_reference_and_outcome_rules(self):
        pack = json.loads(DEMO.read_text(encoding="utf-8"))
        items = pack["items"]
        by = {}
        for event in items[:-1]:
            ledger.validate(event, by)
            by[ledger.sha(ledger.canonical(event).encode("utf-8"))] = event
        forecast, review = items[2], items[-1]
        ledger.validate(review, by)
        self.assertEqual(review["target"], ledger.sha(ledger.canonical(forecast).encode("utf-8")))
        self.assertIn("虚构示例", review["summary"])
        # R11：若该预测已被复核，再对同一 target 追加第二条复核必须拒绝。
        by_after = dict(by)
        by_after[ledger.sha(ledger.canonical(review).encode("utf-8"))] = review
        with self.assertRaises(ValueError) as dup_caught:
            ledger.validate(dict(review, date="2026-07-01", pub="2026-07-01", stage="证伪", amount=5.0), by_after)
        self.assertIn("已有复核", str(dup_caught.exception))

        def rejects(change, fragment):
            candidate = copy.deepcopy(review)
            change(candidate)
            with self.assertRaises(ValueError) as caught:
                ledger.validate(candidate, by)
            self.assertIn(fragment, str(caught.exception))

        rejects(lambda e: e.update(target="f" * 64), "复核须引用本对象的在先任务或预测完整ID")
        rejects(lambda e: e.pop("target"), "复核须引用本对象的在先任务或预测完整ID")
        rejects(lambda e: e.update(key="方法"), "复核须引用本对象的在先任务或预测完整ID")
        rejects(lambda e: e.update(date="2026-03-09", pub="2026-03-09"), "复核须引用本对象的在先任务或预测完整ID")
        rejects(lambda e: e.update(stage="完成"), "请选择复核结果")

        for stage in ("延后", "无法核实", "部分兑现"):
            with self.subTest(open_stage=stage, missing="due"):
                rejects(lambda e, s=stage: e.update(stage=s), "未结事项须设下一次核查")
            with self.subTest(open_stage=stage, missing="risk"):
                def open_without_risk(e, s=stage):
                    e["stage"] = s
                    e["due"] = "2026-08-31"
                    e.pop("risk")
                rejects(open_without_risk, "未结事项须设下一次核查")
            valid_open = copy.deepcopy(review)
            valid_open.update(stage=stage, due="2026-08-31")
            ledger.validate(valid_open, by)
            rejects(lambda e, s=stage: e.update(stage=s, due="2026-06-30"), "核验日须在判断日之后")

        for stage in ("兑现", "证伪", "撤销"):
            with self.subTest(closed_stage=stage):
                rejects(lambda e, s=stage: e.update(stage=s, due="2026-08-31"), "已结事项不设下次日期；请另建新任务")

        for stage in ("兑现", "证伪"):
            with self.subTest(actual_stage=stage, mismatch="unit"):
                rejects(lambda e, s=stage: e.update(stage=s, unit="元"), "对照预测请填实际值并保持单位一致")
            with self.subTest(actual_stage=stage, missing="amount"):
                rejects(lambda e, s=stage: (e.update(stage=s), e.pop("amount")), "对照预测请填实际值并保持单位一致")

        withdrawn = copy.deepcopy(review)
        withdrawn.update(stage="撤销")
        withdrawn.pop("amount")
        withdrawn.pop("unit")
        ledger.validate(withdrawn, by)

        def fact_with_target(e):
            e["kind"] = "事实"
            for key in ("stage", "due", "risk", "amount", "unit"):
                e.pop(key, None)
        rejects(fact_with_target, "目标ID只用于复核")

        # 先用未结复核保留 due，再由后一条复核指向它；最终追溯到原预测。
        first = copy.deepcopy(review)
        first.update(stage="部分兑现", date="2026-06-15", pub="2026-06-15", due="2026-06-30")
        ledger.validate(first, by)
        first_id = ledger.sha(ledger.canonical(first).encode("utf-8"))
        with_chain = dict(by)
        with_chain[first_id] = first
        second = copy.deepcopy(review)
        second.update(target=first_id, date="2026-07-10", pub="2026-07-10", stage="兑现")
        ledger.validate(second, with_chain)
        bad_second = copy.deepcopy(second)
        bad_second["unit"] = "元"
        with self.assertRaises(ValueError) as caught:
            ledger.validate(bad_second, with_chain)
        self.assertIn("对照预测请填实际值并保持单位一致", str(caught.exception))

        # 经真实导入路径提交无效复核：整批拒绝、事件数不变、账本仍可校验。
        self._run("init")
        self._run("import", DEMO)
        bad_pack = copy.deepcopy(pack)
        bad_pack["items"][-1]["target"] = "0" * 64
        bad_file = self.scratch / "bad_review.json"
        bad_file.write_text(json.dumps(bad_pack, ensure_ascii=False), encoding="utf-8")
        proc = self._run("import", bad_file, check=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("复核须引用本对象的在先任务或预测完整ID", proc.stdout + proc.stderr)
        self.assertEqual(self._counts(), (7, 1, 1))
        self.assertIn("完整性通过，事件数 7", self._run("verify").stdout)

    def test_06_r11_r12_r13_r17_hardening(self):
        import center
        db_path = self.home / "资料库" / "投研.sqlite3"
        base_f = dict(
            kind="预测", key="000000", name="示例科技（虚构示例）",
            date="2026-01-10", pub="2026-01-10", author="虚构示例研究员",
            topic="虚构示例·年度扣非（亿元）", summary="虚构示例首版",
            source="虚构示例", risk="虚构示例反证", due="2026-04-30",
            amount=10.0, unit="亿元", base=9.0, low=8.0, high=12.0,
        )
        f2 = dict(base_f, date="2026-02-10", pub="2026-02-10", summary="虚构示例二版", amount=14.0, low=11.0, high=16.0)
        with ledger.open_db(db_path, create=True) as db:
            self.assertEqual(ledger.append(db, [base_f, f2]), 2)
            p1, p2 = ledger.events(db)
            rev = dict(
                kind="复核", key="000000", name="示例科技（虚构示例）",
                date="2026-04-30", pub="2026-04-30", author="虚构示例复核员",
                topic=base_f["topic"], summary="虚构示例结算", source="虚构示例",
                risk="虚构示例复盘", stage="兑现", target=p2["id"], amount=12.0, unit="亿元",
            )
            self.assertEqual(ledger.append(db, [rev]), 1)
            # 重复导入完全相同复核保持幂等
            self.assertEqual(ledger.append(db, [rev]), 0)
            # R12：结算新版后，同序列旧版自动按同口径结算误差
            scores = ledger.scored(ledger.events(db))
            self.assertEqual(scores[1]["error"], -2.0)
            self.assertEqual(scores[0]["actual"], 12.0)
            self.assertEqual(scores[0]["error"], 2.0)
            self.assertEqual(scores[0]["result"], "同口径已结算")
            self.assertEqual(scores[0]["in_range"], 1)
            # R09：sMAPE、区间宽度比与 Winkler 区间评分（α=0.2）
            self.assertAlmostEqual(scores[0]["smape"], round(2 * 2 / (12 + 10), 6))
            self.assertEqual(scores[0]["range_ratio"], round(12 / 8, 4))
            self.assertEqual(scores[0]["interval_score"], 4.0)  # 命中：[8,12] 宽度 4
            self.assertEqual(scores[1]["interval_score"], 5.0)  # 命中：[11,16] 宽度 5
            # 脱靶惩罚检验：构造低估区间的独立序列，验证 10× 脱靶罚分
            miss_f = dict(base_f, topic="虚构示例·脱靶测试（亿元）", amount=10.0, low=9.0, high=11.0)
            self.assertEqual(ledger.append(db, [miss_f]), 1)
            mf = [x for x in ledger.events(db) if x["topic"] == miss_f["topic"]][0]
            miss_r = dict(rev, topic=miss_f["topic"], target=mf["id"], stage="证伪", amount=13.0)
            self.assertEqual(ledger.append(db, [miss_r]), 1)
            ms = [s for s in ledger.scored(ledger.events(db)) if s["id"] == mf["id"]][0]
            self.assertEqual(ms["in_range"], 0)
            self.assertEqual(ms["interval_score"], 22.0)  # 宽度 2 + 10*(13-11)=22
            # R11：禁止对已复核目标再次挂载新复核洗白结论
            wash = dict(rev, date="2026-05-01", pub="2026-05-01", stage="证伪", amount=5.0)
            with self.assertRaises(ValueError) as cm:
                ledger.append(db, [wash])
            self.assertIn("已有复核", str(cm.exception))
            # R13：研究池状态与模拟目标一致性校验
            sim0 = dict(
                kind="模拟决策", key="000000", name="示例科技（虚构示例）",
                date="2026-03-01", pub="2026-03-01", author="虚构示例研究员",
                topic="虚构示例·模拟目标", summary="虚构示例", source="虚构示例",
                risk="虚构示例", due="2026-06-01", amount=0, unit="%", peer="现金",
            )
            with self.assertRaises(ValueError) as cm:
                ledger.append(db, [sim0])
            self.assertIn("先加入研究池", str(cm.exception))
            pool_focus = dict(sim0, kind="研究池", stage="重点", topic="虚构示例·入池")
            pool_focus.pop("amount"); pool_focus.pop("unit"); pool_focus.pop("peer")
            with self.assertRaises(ValueError) as cm:
                ledger.append(db, [pool_focus, dict(sim0, amount=10)])
            self.assertIn("核心候选或模拟持有", str(cm.exception))
            pool_hold = dict(pool_focus, stage="模拟持有")
            with self.assertRaises(ValueError) as cm:
                ledger.append(db, [pool_hold])
            self.assertIn("须对应非零模拟目标", str(cm.exception))
            # 合法：同日核心候选+非零权重，随后同日清零+已排除
            pool_core = dict(pool_focus, stage="核心候选")
            self.assertEqual(ledger.append(db, [pool_core, dict(sim0, amount=10)]), 2)
            pool_excl = dict(pool_focus, date="2026-03-10", pub="2026-03-10", stage="已排除")
            with self.assertRaises(ValueError) as cm:
                ledger.append(db, [pool_excl])
            self.assertIn("先将模拟目标归零", str(cm.exception))
            self.assertEqual(ledger.append(db, [dict(sim0, date="2026-03-10", pub="2026-03-10", amount=0), pool_excl]), 2)
            self.assertEqual(ledger.verify(db), 9)
        # R17：CSV 注入转义保留纯负数字符串，拦截公式注入
        out = center.csv_bytes([{"a": "-12.5", "b": "-1+1", "c": "=SUM(A1)", "d": "+0.5%", "e": "@cmd"}], ["a", "b", "c", "d", "e"]).decode("utf-8-sig")
        self.assertIn("-12.5", out)
        self.assertNotIn("'-12.5", out)
        self.assertIn("'-1+1", out)
        self.assertIn("'=SUM(A1)", out)
        self.assertIn("'@cmd", out)

    def test_07_external_cas_and_legacy_migration(self):
        import zlib
        self._run("init")
        self._run("import", DEMO)
        # 归档原件写入外部原件库，SQLite blob.raw 仅存空占位，verify 与 verify --full 均通过
        cas_files = list((self.home / "资料库" / "原件库").rglob("*.zlib"))
        self.assertEqual(len(cas_files), 1)
        with closing(sqlite3.connect(str(self.home / "资料库" / "投研.sqlite3"))) as db:
            self.assertEqual(db.execute("SELECT sum(length(raw)) FROM blob").fetchone()[0], 0)
        self.assertIn("完整性通过，事件数 7", self._run("verify").stdout)
        self.assertIn("全量原件哈希", self._run("verify", "--full").stdout)
        # 异地 restore 自动镜像外部原件库
        other = self.scratch / "restored" / "copy.sqlite3"
        backed = Path(self._run("backup").stdout.strip().splitlines()[-1])
        self._run("restore", backed, other)
        self.assertEqual(len(list((other.parent / "原件库").rglob("*.zlib"))), 1)
        with ledger.open_db(other) as db:
            self.assertEqual(ledger.verify(db, full=True), 7)
        # 旧版内嵌 blob 数据库仍可读，且可无损迁移至外部 CAS
        legacy_home = self._new_home("legacy")
        legacy_db = legacy_home / "资料库" / "投研.sqlite3"
        payload = b"legacy inline original bytes " * 500
        uid = ledger.sha(payload)
        with ledger.open_db(legacy_db, create=True) as db:
            db.execute("INSERT INTO blob VALUES(?, ?)", (uid, zlib.compress(payload, 6)))
            db.execute(
                "INSERT INTO source(kind,period,cut,label,digest,logged) VALUES(?,?,?,?,?,?)",
                ("报告", "旧稿", "2026-03-01", "old.md", uid, ledger.now()),
            )
            self.assertEqual(ledger.raw(db, uid), payload)
            self.assertEqual(ledger.verify(db, full=True), 0)
        migrated = self.scratch / "migrated" / "投研.sqlite3"
        proc = self._run("migrate", migrated, home=legacy_home)
        self.assertIn("迁移完成", proc.stdout)
        with ledger.open_db(migrated) as db:
            self.assertEqual(ledger.raw(db, uid), payload)
            self.assertEqual(ledger.verify(db, full=True), 0)
            self.assertEqual(db.execute("SELECT length(raw) FROM blob WHERE digest=?", (uid,)).fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
