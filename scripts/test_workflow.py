import copy
import hashlib
import json
import os
import shutil
import tempfile
import unittest
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from unittest.mock import patch

from common import read_json, write_json, write_text
from depth import DEFAULT_LEVELS, depth_markdown, validate_depth_plan
from pdf_pages import selected_pages
from scan_materials import scan_materials
from knowledge import (HISTORY_NOTICE, accuracy_report, assessment_state, independently_checked,
                       knowledge_view, mastery_basis, migrate_knowledge, pending_facts, validate_knowledge)
from render import heatmap, initialize, render_outputs, review_schedule, snapshot_period
from session_clock import archive_finished, check_daily_budget, elapsed, snapshot, transition
from validate import planned_coverage_warnings, validate, validate_course_plan


POLICY = {"stop_concepts_before_end_minutes": 10, "stop_questions_before_end_minutes": 5, "notice_elapsed_minutes": [20, 40]}
START = datetime(2026, 10, 16, 14, 35, 31, tzinfo=ZoneInfo("Asia/Shanghai"))


class WorkflowTests(unittest.TestCase):
    def test_calendar_plan_is_visible_and_checks_every_day(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            initialize(root, "测试课程", "三日内完成入门", "Asia/Shanghai")
            course = read_json(root, "data/course.json")
            course["planning"] = {"status": "active", "effective_date": "2026-10-16", "deadline_date": "2026-10-18", "deadline_basis": "用户选定", "revision": 1}
            course["stages"] = [{"title": "入门", "goal": "能独立解释", "status": "进行中", "planned_start": "2026-10-16", "planned_end": "2026-10-18"}]
            course["modules"] = [{"id": "M1", "title": "基础", "topics": ["概念"], "status": "进行中", "planned_start": "2026-10-16", "planned_end": "2026-10-18"}]
            course["daily_plan"] = [
                {"date": "2026-10-16", "minutes": 30, "module_id": "M1", "focus": "概念与例子", "outcome": "能说明输入输出"},
                {"date": "2026-10-17", "minutes": 0, "module_id": None, "focus": "休息", "outcome": "不安排新课"},
                {"date": "2026-10-18", "minutes": 45, "module_id": "M1", "focus": "独立应用", "outcome": "完成一题"},
            ]
            write_json(root, "data/course.json", course)
            self.assertEqual(validate_course_plan(course), [])
            output = render_outputs(root)
            self.assertIn("2026-10-16 ～ 2026-10-18", output["plan.html"])
            self.assertIn("独立应用", output["schedule.html"])
            self.assertIn("每日计划", output["index.html"])
            course["daily_plan"].pop(1)
            self.assertIn("每日简纲没有覆盖生效日至截止日的每一天", validate_course_plan(course))

    def test_planned_units_show_the_prepared_date_and_check_session_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            initialize(root, "测试课程", "完成两次入门课", "Asia/Shanghai")
            course = read_json(root, "data/course.json")
            course["planning"] = {"status": "active", "effective_date": "2026-10-16",
                                  "deadline_date": "2026-10-17", "deadline_basis": "用户选定"}
            window = {"planned_start": "2026-10-16", "planned_end": "2026-10-17"}
            course["stages"] = [{"title": "入门", "goal": "能完成查询", "status": "进行中", **window}]
            course["modules"] = [{"id": "M1", "title": "基础", "status": "进行中", **window}]
            unit = {"kind": "new", "knowledge_id": "query-route", "title": "定位记录", "minutes": 15,
                    "goal": "给定输入写出定位路径", "stop_when": "能说明候选范围如何缩小"}
            course["daily_plan"] = [
                {"date": "2026-10-16", "minutes": 20, "focus": "前一场", "outcome": "完成前置"},
                {"date": "2026-10-17", "minutes": 20, "focus": "下一场", "outcome": "完成查询",
                 "units": [unit, {"kind": "reserve", "title": "收尾", "minutes": 5, "goal": "连接后续"}]},
            ]
            progress = read_json(root, "data/progress.json")
            progress["next_session"]["planned_date"] = "2026-10-17"
            write_json(root, "data/course.json", course)
            write_json(root, "data/progress.json", progress)
            self.assertEqual(validate_course_plan(course), [])
            with patch("render.current_time", return_value=START):
                outputs = render_outputs(root)
            self.assertIn("定位记录 | 15", outputs["records/下次学习小纲.md"])
            self.assertNotIn("前一场", outputs["records/下次学习小纲.md"])
            self.assertIn("15 分钟 · 新授 · 定位记录", outputs["schedule.html"])
            self.assertIn("15 分钟 · 新授 · 定位记录", outputs["plan.html"])
            course["daily_plan"][0]["units"] = [dict(unit)]
            errors = validate_course_plan(course)
            self.assertTrue(any("估时合计" in error for error in errors))
            self.assertTrue(any("新授目标重复" in error for error in errors))

    def test_earlier_coverage_warns_about_future_new_unit_only(self):
        unit = {"kind": "new", "knowledge_id": "query-route"}
        course = {"daily_plan": [
            {"date": "2026-10-16", "units": [unit]},
            {"date": "2026-10-17", "units": [unit, dict(unit, kind="review"), dict(unit, knowledge_id="query-result")]},
        ]}
        progress = {"knowledge": [
            {"id": "query-route", "evidence_history": [{"date": "2026-10-16", "dimension": "讲解", "status": "已讲解"}]},
            {"id": "query-result", "evidence_history": [{"date": "2026-10-16", "dimension": "作答", "status": "未通过"}]},
        ]}
        warnings = planned_coverage_warnings(course, progress, START.date())
        self.assertEqual(len(warnings), 1)
        self.assertIn("2026-10-17 新授 query-route", warnings[0])

    def started(self, minutes=60):
        return transition({"status": "idle"}, "start", POLICY, START, minutes=minutes)

    def test_review_clock_accumulates_across_segments_and_excludes_pause(self):
        def at(minutes):
            return START + timedelta(minutes=minutes)
        session = transition({}, "start", POLICY, START, 60, review_minutes=5, segment="review")
        session = transition(session, "tick", POLICY, at(2), segment="mainline")
        session = transition(session, "tick", POLICY, at(15), segment="review")
        session = transition(session, "pause", POLICY, at(16), reason="休息")
        self.assertEqual(snapshot(session, POLICY, at(25))["review"]["elapsed_seconds"], 180)
        session = transition(session, "resume", POLICY, at(26))
        session = transition(session, "tick", POLICY, at(27), segment="review")
        self.assertEqual(snapshot(session, POLICY, at(28))["review"]["remaining_seconds"], 0)
        self.assertIn("回顾额度已用完", snapshot(session, POLICY, at(28))["next_action"])
        session = transition(session, "tick", POLICY, at(29), segment="mainline")
        self.assertEqual(snapshot(session, POLICY, at(40))["review"]["elapsed_seconds"], 360)
        self.assertEqual(snapshot(session, POLICY, at(70))["phase"], "close_now")

    def test_review_budget_scope_and_legacy_sessions(self):
        for budget in (-1, 65, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                transition({}, "start", POLICY, START, 60, review_minutes=budget)
        with self.assertRaises(ValueError):
            transition({}, "start", POLICY, START, 60, review_only=True, review_minutes=5)
        self.assertNotIn("review", snapshot(self.started(), POLICY, START))
        session = transition({}, "start", POLICY, START, 60, review_minutes=0)
        self.assertEqual(snapshot(session, POLICY, START)["review"]["remaining_seconds"], 0)

    def test_continue_keeps_original_start(self):
        session = self.started()
        updated = transition(session, "tick", POLICY, START + timedelta(minutes=23))
        self.assertEqual(updated["started_at"], session["started_at"])
        self.assertEqual(snapshot(updated, POLICY, START + timedelta(minutes=23))["remaining_seconds"], 37 * 60)
        with self.assertRaises(ValueError):
            transition(updated, "start", POLICY, START + timedelta(minutes=23), minutes=60)

    def test_finish_while_paused_excludes_pause_without_resuming(self):
        session = self.started(120)
        pause_at = START + timedelta(minutes=37, seconds=50)
        paused = transition(session, "pause", POLICY, pause_at, reason="用户暂停")
        finish_at = pause_at + timedelta(hours=2, minutes=8)
        ended = transition(paused, "finish", POLICY, finish_at, reason="用户今天到此结束")
        self.assertEqual(ended["status"], "ended")
        self.assertEqual(elapsed(ended, finish_at), 37 * 60 + 50)
        self.assertEqual(ended["pauses"][-1]["end"], finish_at.isoformat())
        self.assertEqual(ended["deadline_at"], (START + timedelta(minutes=120) + (finish_at - pause_at)).isoformat())

    def test_deadline_boundaries(self):
        session = self.started()
        for minutes, expected in [(49, "learn"), (50, "consolidate"), (52, "consolidate"), (55, "wrap_up"), (60, "close_now"), (63, "close_now")]:
            self.assertEqual(snapshot(session, POLICY, START + timedelta(minutes=minutes))["phase"], expected)
        self.assertEqual(snapshot(session, POLICY, START + timedelta(minutes=63))["overtime_seconds"], 180)

    def test_short_session_uses_own_deadline(self):
        session = self.started(25)
        self.assertEqual(snapshot(session, POLICY, START + timedelta(minutes=17))["phase"], "consolidate")
        self.assertEqual(snapshot(session, POLICY, START + timedelta(minutes=20))["phase"], "wrap_up")

    def test_deadline_mode_keeps_teaching_until_exact_deadline(self):
        policy = dict(POLICY, end_mode="deadline")
        session = transition({"status": "idle"}, "start", policy, START, minutes=2)
        self.assertEqual(session["closing_windows"], {"stop_concepts_before_end_minutes": 0, "stop_questions_before_end_minutes": 0})
        for seconds, phase in ((0, "learn"), (119, "learn"), (120, "close_now"), (171, "close_now")):
            info = snapshot(session, POLICY, START + timedelta(seconds=seconds))
            self.assertEqual(info["end_mode"], "deadline")
            self.assertEqual(info["phase"], phase)
            self.assertEqual(info["overtime_seconds"], max(0, seconds - 120))
        paused = transition(session, "pause", policy, START + timedelta(seconds=30), reason="用户休息")
        resumed = transition(paused, "resume", policy, START + timedelta(seconds=90))
        self.assertEqual(snapshot(resumed, policy, START + timedelta(seconds=179))["phase"], "learn")
        self.assertEqual(snapshot(resumed, policy, START + timedelta(seconds=180))["phase"], "close_now")
        review = transition({"status": "idle"}, "start", policy, START, minutes=2, review_only=True)
        self.assertEqual(snapshot(review, policy, START)["phase"], "consolidate")

    def test_end_mode_overrides_and_legacy_windows_are_stable(self):
        session = transition({"status": "idle"}, "start", dict(POLICY, end_mode="deadline"), START,
                             minutes=60, end_mode="windows")
        self.assertEqual(snapshot(session, POLICY, START + timedelta(minutes=55))["phase"], "wrap_up")
        for mode in ("invalid", False):
            with self.assertRaises(ValueError):
                transition({"status": "idle"}, "start", POLICY, START, minutes=60, end_mode=mode)
        for concepts, questions in ((1, 0), (0, 1), (False, 0)):
            with self.assertRaises(ValueError):
                transition({"status": "idle"}, "start", POLICY, START, minutes=60,
                           end_mode="deadline", concept_window=concepts, question_window=questions)
        with self.assertRaises(ValueError):
            transition(session, "tick", POLICY, START, end_mode="deadline")
        legacy_policy = dict(POLICY, stop_concepts_before_end_minutes=0.01, stop_questions_before_end_minutes=0)
        legacy = transition({"status": "idle"}, "start", legacy_policy, START, minutes=60)
        legacy.pop("end_mode")
        before = copy.deepcopy(legacy)
        self.assertEqual(snapshot(legacy, dict(POLICY, end_mode="deadline"), START + timedelta(seconds=3599))["phase"], "learn")
        self.assertEqual(snapshot(legacy, POLICY, START + timedelta(seconds=3600))["phase"], "close_now")
        self.assertEqual(legacy, before)

    def test_pause_requires_reason_and_adjusts_deadline(self):
        session = self.started()
        with self.assertRaises(ValueError):
            transition(session, "pause", POLICY, START + timedelta(minutes=20))
        paused = transition(session, "pause", POLICY, START + timedelta(minutes=20), reason="用户明确休息")
        resumed = transition(paused, "resume", POLICY, START + timedelta(minutes=30))
        self.assertEqual(elapsed(resumed, START + timedelta(minutes=35)), 25 * 60)
        self.assertEqual(resumed["deadline_at"], (START + timedelta(minutes=70)).isoformat())

    def test_real_1016_duration_and_closed_tick(self):
        ended = transition(self.started(), "finish", POLICY, START + timedelta(minutes=56, seconds=26), reason="用户在收尾窗口要求结束")
        self.assertEqual(elapsed(ended, START + timedelta(hours=2)), 3386)
        self.assertEqual(transition(ended, "tick", POLICY, START + timedelta(hours=2)), ended)
        self.assertEqual(snapshot(ended, POLICY, START + timedelta(hours=2))["remaining_seconds"], 214)

    def test_extension_needs_explicit_reason(self):
        session = self.started()
        with self.assertRaises(ValueError):
            transition(session, "extend", POLICY, START + timedelta(minutes=50), minutes=10)
        extended = transition(session, "extend", POLICY, START + timedelta(minutes=50), minutes=10, reason="用户明确再加10分钟")
        self.assertEqual(extended["budget_seconds"], 4200)

    def test_selected_pdf_pages_and_limits(self):
        self.assertEqual(selected_pages("6-8,8,10", 52), [6, 7, 8, 10])
        for value in ("0-3", "51-54", "8-6", "1-52"):
            with self.assertRaises(ValueError):
                selected_pages(value, 52)

    def test_new_session_does_not_reset_daily_budget(self):
        course = {"time_policy": {"weekday_minutes": 60, "weekend_minutes": 180}}
        progress = {"days": [{"date": "2026-10-16", "duration_seconds": 3386}]}
        with self.assertRaises(ValueError):
            check_daily_budget(course, progress, START, 60, None)
        check_daily_budget(course, progress, START, 3, None)
        with self.assertRaises(ValueError):
            check_daily_budget(course, progress, START, 10, "普通原因备注")
        check_daily_budget(course, progress, START, 10, "用户明确另加10分钟", override=True)

    def test_first_session_checks_weekday_weekend_and_zero_budget(self):
        course = {"time_policy": {"weekday_minutes": 60, "weekend_minutes": 180}}
        for at, requested in ((START, 61), (START + timedelta(days=1), 181)):
            with self.assertRaises(ValueError):
                check_daily_budget(course, {"days": []}, at, requested, None)
        self.assertEqual(check_daily_budget(course, {"days": []}, START, 60, None)["over_budget_seconds"], 0)
        course["time_policy"]["weekday_minutes"] = 0
        with self.assertRaises(ValueError):
            check_daily_budget(course, {"days": []}, START, 1, None)

    def test_extension_counts_completed_and_current_session_once(self):
        course = {"time_policy": {"weekday_minutes": 60}}
        progress = {"days": [{"date": START.date().isoformat(), "duration_seconds": 600}]}
        active = self.started(40)
        with self.assertRaises(ValueError):
            check_daily_budget(course, progress, START + timedelta(minutes=30), 15, "延长15分钟", session=active)
        report = check_daily_budget(course, progress, START + timedelta(minutes=30), 15, "用户明确另加15分钟", session=active, override=True)
        self.assertEqual(report["projected_seconds"], 65 * 60)
        self.assertEqual(report["over_budget_seconds"], 300)
        report = check_daily_budget(course, progress, START + timedelta(minutes=50), 5, "用户明确加5分钟", session=active)
        self.assertEqual(report["planned_session_seconds"], 50 * 60)

    def test_unknown_time_keeps_known_lower_bound_in_budget_check(self):
        course = {"time_policy": {"weekday_minutes": 60}}
        progress = {"days": [{"date": START.date().isoformat(), "duration_seconds": 7200, "has_unknown_duration": True}]}
        with self.assertRaisesRegex(ValueError, "120分"):
            check_daily_budget(course, progress, START, 30, "普通说明")
        report = check_daily_budget(course, progress, START, 30, "用户明确本次另学30分钟", override=True)
        self.assertTrue(report["has_unknown_duration"])
        self.assertEqual(report["projected_seconds"], 150 * 60)
        self.assertEqual(report["over_budget_seconds"], 90 * 60)

    def test_short_course_requires_usable_windows_or_review_mode(self):
        for minutes in (10, 8, 5, 3):
            with self.assertRaises(ValueError):
                self.started(minutes)
        session = transition({"status": "idle"}, "start", POLICY, START, minutes=8, concept_window=3, question_window=1)
        self.assertEqual(snapshot(session, POLICY, START)["phase"], "learn")
        self.assertEqual(snapshot(session, POLICY, START + timedelta(minutes=5))["phase"], "consolidate")
        self.assertEqual(snapshot(session, POLICY, START + timedelta(minutes=7))["phase"], "wrap_up")
        review = transition({"status": "idle"}, "start", POLICY, START, minutes=8, review_only=True)
        self.assertEqual(snapshot(review, POLICY, START)["phase"], "consolidate")
        for concepts, questions in ((1, 2), (-1, 0), (float("nan"), 1)):
            with self.assertRaises(ValueError):
                transition({"status": "idle"}, "start", POLICY, START, minutes=8, concept_window=concepts, question_window=questions)

    def test_cli_rejects_budget_overrun_without_mutating_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "测试课程", "预算边界", "Asia/Shanghai")
            course = read_json(root, "data/course.json")
            course["time_policy"].update(weekday_minutes=30, weekend_minutes=30)
            write_json(root, "data/course.json", course)
            command = [sys.executable, "-B", str(Path(__file__).with_name("session_clock.py")), "--root", str(root)]
            before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            failed = subprocess.run(command + ["start", "--minutes", "40", "--reason", "普通说明"], capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(before, {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()})
            subprocess.run(command + ["start", "--minutes", "20"], check=True, capture_output=True, text=True)
            before = (root / "data/session.json").read_bytes()
            failed = subprocess.run(command + ["extend", "--minutes", "20", "--reason", "普通说明"], capture_output=True, text=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(before, (root / "data/session.json").read_bytes())
            allowed = subprocess.run(command + ["extend", "--minutes", "20", "--reason", "用户明确本次再加20分钟", "--override-daily-budget"], check=True, capture_output=True, text=True)
            self.assertEqual(json.loads(allowed.stdout)["daily_budget_check"]["over_budget_seconds"], 600)

    def test_overlapping_pauses_are_rejected(self):
        session = self.started()
        session["pauses"] = [{"start": (START + timedelta(minutes=10)).isoformat(), "end": (START + timedelta(minutes=20)).isoformat()}, {"start": (START + timedelta(minutes=15)).isoformat(), "end": (START + timedelta(minutes=25)).isoformat()}]
        with self.assertRaises(ValueError):
            elapsed(session, START + timedelta(minutes=40))

    def test_unknown_time_is_not_budget_or_zero(self):
        data = {"days": [{"date": "2026-10-15", "duration_seconds": None, "title": "历史学习", "record": None}]}
        output = heatmap(data, START.date())
        self.assertIn("已学习，用时未知", output)
        self.assertIn('class="day unknown"', output)
        self.assertNotIn("已确认用时 60分", output)

    def test_build_is_repeatable_and_checker_catches_stale_links(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "测试课程", "测试目标", "Asia/Shanghai")
            outputs = render_outputs(root)
            for path, content in outputs.items():
                write_text(root / path, content)
            self.assertEqual(outputs, render_outputs(root))
            report = validate(root)
            self.assertTrue(report["ok"], report)
            write_text(root / "index.html", outputs["index.html"] + '<a href="missing.html">错误链接</a>')
            errors = validate(root)["errors"]
            self.assertTrue(any("链接目标不存在" in error for error in errors))
            self.assertTrue(any("生成视图过期" in error for error in errors))

    def test_finished_session_archive_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "测试课程", "测试目标", "Asia/Shanghai")
            ended = transition(self.started(), "finish", POLICY, START + timedelta(minutes=56, seconds=26), reason="用户结束")
            archive_finished(root, ended, POLICY)
            archive_finished(root, copy.deepcopy(ended), POLICY)
            progress = read_json(root, "data/progress.json")
            self.assertEqual(len(progress["sessions"]), 1)
            self.assertEqual(len(progress["days"]), 1)
            self.assertEqual(progress["days"][0]["duration_seconds"], 3386)

    def test_archiving_known_part_preserves_unknown_day(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "测试课程", "未知时长", "Asia/Shanghai")
            progress = read_json(root, "data/progress.json")
            progress["days"] = [{"date": START.date().isoformat(), "title": "原历史", "duration_seconds": None, "record": None}]
            write_json(root, "data/progress.json", progress)
            ended = transition(self.started(), "finish", POLICY, START + timedelta(minutes=8), reason="结束")
            archive_finished(root, ended, POLICY)
            progress = read_json(root, "data/progress.json")
            self.assertEqual(progress["days"][0]["duration_seconds"], 480)
            self.assertTrue(progress["days"][0]["has_unknown_duration"])
            self.assertIn("另有未可靠计时部分", render_outputs(root)["index.html"])

    def test_archive_preserves_known_time_without_old_session_details(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "测试课程", "历史时长", "Asia/Shanghai")
            progress = read_json(root, "data/progress.json")
            progress["days"] = [{"date": START.date().isoformat(), "title": "可靠旧时长", "duration_seconds": 600, "record": None}]
            write_json(root, "data/progress.json", progress)
            ended = transition(self.started(), "finish", POLICY, START + timedelta(minutes=8), reason="结束")
            archive_finished(root, ended, POLICY)
            self.assertEqual(read_json(root, "data/progress.json")["days"][0]["duration_seconds"], 1080)
            archive_finished(root, ended, POLICY)
            self.assertEqual(read_json(root, "data/progress.json")["days"][0]["duration_seconds"], 1080)

    def test_knowledge_keeps_dimensions_and_validates_retention_dates(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "测试课程", "证据校验", "Asia/Shanghai")
            write_text(root / "record.md", "真实证据的测试夹具")
            first = {"id": "first", "dimension": "作答", "status": "当场订正", "date": "2026-10-16", "summary": "局部订正", "source": "record.md"}
            transfer = {"id": "transfer", "dimension": "迁移", "status": "迁移正确", "date": "2026-10-16", "summary": "改变输入后独立正确", "source": "record.md"}
            retention = {"id": "retention", "dimension": "延迟保持", "status": "隔日正确", "date": "2026-10-16", "summary": "复查正确", "source": "record.md", "baseline_id": "first"}
            entry = {"id": "point", "title": "知识点", "evidence_history": [first, transfer], "review_status": "待隔日检查"}
            self.assertEqual(validate_knowledge(root, [entry]), [])
            entry["evidence_history"].append(retention)
            self.assertTrue(validate_knowledge(root, [entry]))
            retention["date"] = "2026-10-17"
            self.assertEqual(validate_knowledge(root, [entry]), [])
            view = knowledge_view(entry)
            self.assertEqual(len(view["evidence"]), 3)
            self.assertEqual(view["history"][0], first)
            retention["baseline_id"] = "missing"
            self.assertTrue(validate_knowledge(root, [entry]))
            transfer["status"] = "不存在的状态"
            self.assertTrue(validate_knowledge(root, [entry]))
            progress = read_json(root, "data/progress.json")
            progress["knowledge"] = [entry]
            write_json(root, "data/progress.json", progress)
            self.assertFalse(validate(root, check_generated=False)["ok"])

    def test_knowledge_migration_preserves_summary_without_new_evidence(self):
        old = {"status": "当场订正，隔日待查", "evidence": "原文订正摘要", "last_verified": "2026-10-16", "source": "原记录.md"}
        entry = dict(old, id="point", title="知识点")
        progress = {"knowledge": [entry]}
        self.assertEqual(migrate_knowledge(progress), 1)
        self.assertEqual(entry["legacy_summary"], old)
        self.assertEqual(entry["evidence_history"], [])
        self.assertEqual(entry["review_status"], "待隔日检查")
        self.assertEqual(migrate_knowledge(progress), 0)

    def test_review_date_uses_last_planned_learning_day_and_carries_over(self):
        course = {"timezone": "Asia/Shanghai", "cycle": {"review_weekday": 6}}
        period = {"id": "week", "start": "2026-10-12", "end": "2026-10-18", "planned_learning_dates": ["2026-10-12", "2026-10-16"]}
        progress = {"periods": [period]}
        with patch("render.current_time", return_value=START + timedelta(days=3)):
            row = review_schedule(course, progress)[0]
            self.assertEqual(row["date"], "2026-10-16")
            self.assertIn("待补复盘", row["status"])
        del period["planned_learning_dates"]
        self.assertEqual(review_schedule(course, progress)[0]["date"], "2026-10-18")
        course["cycle"]["planned_weekdays"] = [0, 2, 4]
        self.assertEqual(review_schedule(course, progress)[0]["date"], "2026-10-16")

    def test_imported_links_are_graded_and_missing_images_still_fail(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "测试课程", "导入边界", "Asia/Shanghai")
            body = root / "materials/parsed/book/正文.md"
            write_text(body, "[辅助目录](missing.md)")
            report = validate(root, check_generated=False)
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["material_issues"][0]["severity"], "warning")
            self.assertFalse(validate(root, check_generated=False, strict_materials=True)["ok"])
            write_text(body, "![必要示意图](missing.png)")
            self.assertFalse(validate(root, check_generated=False)["ok"])
            write_text(body, '<img src="missing.png">')
            write_text(root / "materials/parsed/book/正文.html", body.read_text())
            self.assertFalse(validate(root, check_generated=False)["ok"])
            quick = validate(root, check_generated=False, quick=True)
            self.assertTrue(quick["ok"])
            self.assertFalse(quick["source_fingerprints_checked"])
            self.assertFalse(quick["imported_documents_checked"])
            write_text(root / "index.html", '<a href="materials/parsed/book/missing.md">教材正文</a>')
            self.assertFalse(validate(root, check_generated=False)["ok"])

    def test_quick_validation_skips_full_source_fingerprints(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "测试课程", "轻量检查", "Asia/Shanghai")
            (root / "materials/book.pdf").write_bytes(b"source fixture")
            write_json(root, "materials/catalogue.json", {"sources": [{"id": "book", "path": "materials/book.pdf", "sha256": "wrong", "page_count": 1}]})
            self.assertFalse(validate(root, check_generated=False)["ok"])
            with patch("validate.hashlib.sha256", side_effect=AssertionError("quick 不应读取全文指纹")):
                self.assertTrue(validate(root, check_generated=False, quick=True)["ok"])

    def test_clock_command_updates_reading_views(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "测试课程", "测试目标", "Asia/Shanghai")
            command = [sys.executable, "-B", str(Path(__file__).with_name("session_clock.py")), "--root", str(root), "start", "--minutes", "25"]
            subprocess.run(command, check=True, capture_output=True, text=True)
            self.assertIn("本场进行中", (root / "index.html").read_text())
            self.assertTrue(validate(root)["ok"])

    def test_period_snapshot_requires_actual_review_and_keeps_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "测试课程", "测试目标", "Asia/Shanghai")
            progress = read_json(root, "data/progress.json")
            period = {"id": "2026-W42", "start": "2026-10-12", "end": "2026-10-18", "status": "待复盘", "review_plan": []}
            progress["periods"] = [period]
            write_json(root, "data/progress.json", progress)
            with self.assertRaises(ValueError):
                snapshot_period(root, period["id"])
            write_text(root / "records/review-evidence.md", "测试夹具中的实际复盘记录")
            period.update({"status": "已复盘", "review_completed_at": "2026-10-18T15:00:00+08:00", "review_evidence": "records/review-evidence.md"})
            progress["days"] = [{"date": "2026-10-05", "duration_seconds": None}, {"date": "2026-10-16", "duration_seconds": 600}]
            progress["mistakes"] = [{"id": "old", "date": "2026-10-05", "original": "原答", "correction": "订正", "latest_note": "周期后复查正确", "latest_date": "2026-10-20"},
                                    {"id": "new", "date": "2026-10-16", "original": "本周期原答", "correction": "订正"},
                                    {"id": "later", "date": "2026-10-19", "original": "后续周期原答", "correction": "订正"}]
            write_json(root, "data/progress.json", progress)
            generated_at = START + timedelta(days=7)
            with patch("render.current_time", return_value=generated_at):
                snapshot_period(root, period["id"])
            frozen = read_json(root, "records/periods/2026-W42.json")
            self.assertEqual(frozen["snapshot"]["generated_at"], generated_at.isoformat())
            self.assertEqual(frozen["snapshot"]["state_basis"], "generation_time")
            self.assertEqual([day["date"] for day in frozen["days"]], ["2026-10-16"])
            self.assertEqual([mistake["id"] for mistake in frozen["mistakes"]], ["old", "new"])
            self.assertEqual(frozen["mistakes"][0]["latest_date"], "2026-10-20")
            before = (root / "records/periods/2026-W42.json").read_bytes()
            with self.assertRaises(ValueError):
                snapshot_period(root, period["id"])
            self.assertEqual((root / "records/periods/2026-W42.json").read_bytes(), before)

    def parsed_fixture(self, root):
        initialize(root, "测试课程", "测试目标", "Asia/Shanghai")
        directory = root / "materials/parsed/book"
        directory.mkdir(parents=True, exist_ok=True)
        body = directory / "正文.md"
        body.write_text("旧正文", encoding="utf-8")
        manifest = {"source_id": "book", "source_sha256": "original-pdf", "files": [
            {"path": body.name, "sha256": hashlib.sha256(body.read_bytes()).hexdigest()}]}
        write_json(root, "materials/parsed/book/import-manifest.json", manifest)
        write_json(root, "materials/catalogue.json", {"sources": [{"id": "book", "sha256": "original-pdf", "parsed": {
            "directory": "materials/parsed/book", "status": "partial", "manifest": "materials/parsed/book/import-manifest.json"}}]})
        return directory, body

    def test_parsed_scan_is_read_only_and_reuses_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.parsed_fixture(root)
            before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            report = scan_materials(root)
            self.assertFalse(report["needs_import"])
            self.assertEqual(report["sources"][0]["state"], "unchanged")
            self.assertEqual(report["sources"][0]["registered_quality_status"], "partial")
            self.assertEqual(before, {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()})

    def test_parsed_scan_detects_content_change_with_same_size_and_mtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, body = self.parsed_fixture(root)
            original = body.stat()
            body.write_text("新正文", encoding="utf-8")
            os.utime(body, ns=(original.st_atime_ns, original.st_mtime_ns))
            self.assertEqual(body.stat().st_size, original.st_size)
            report = scan_materials(root)
            self.assertEqual(report["sources"][0]["modified"], [body.name])
            self.assertTrue(report["needs_import"])

    def test_parsed_scan_detects_assets_missing_and_unassigned_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, body = self.parsed_fixture(root)
            body.unlink()
            (directory / "图.png").write_bytes(b"fixture-image")
            (root / "materials/parsed/新资料.md").write_text("新资料", encoding="utf-8")
            report = scan_materials(root)
            self.assertEqual(report["sources"][0]["missing"], [body.name])
            self.assertEqual(report["sources"][0]["added"], ["图.png"])
            self.assertEqual(report["unassigned_files"], ["新资料.md"])
            self.assertTrue(report["needs_import"])

    def test_parsed_scan_reports_invalid_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, body = self.parsed_fixture(root)
            (directory / "import-manifest.json").write_text("{bad", encoding="utf-8")
            report = scan_materials(root)
            self.assertTrue(report["needs_import"])
            self.assertTrue(report["sources"][0]["issues"])

    def test_relocated_skill_builds_and_checks_paths_with_spaces(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "学习项目 with spaces"
            relocated = root / ".agents/skills/自定义位置"
            shutil.copytree(Path(__file__).resolve().parents[1], relocated, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            script = relocated / "scripts/render.py"
            subprocess.run([sys.executable, "-B", str(script), "--root", str(root), "init", "--title", "测试", "--goal", "迁移验证"], check=True, capture_output=True, text=True)
            course = read_json(root, "data/course.json")
            self.assertEqual(course["skill_path"], ".agents/skills/自定义位置/SKILL.md")
            self.assertIn(".agents/skills/自定义位置/scripts/render.py", (root / "学习上下文.md").read_text())
            subprocess.run([sys.executable, "-B", str(relocated / "scripts/validate.py"), "--root", str(root)], check=True, capture_output=True, text=True)


class AccuracyTests(unittest.TestCase):
    def question(self, question_id="q1", provenance="自编", check=None):
        result = {"id": question_id, "provenance": provenance, "source": "record.md",
                  "answer_source": "夹具参考答案", "verification": "测试夹具",
                  "knowledge_ids": ["k1"], "exposure": {"answered": True}}
        if check is not None:
            result["independent_check"] = check
        return result

    def event(self, event_id="e1", question_ids=None, **assessment):
        return {"id": event_id, "dimension": "作答", "status": "独立正确", "date": "2026-10-16",
                "summary": "用户自行完成", "source": "record.md",
                "assessment": {"mode": "独立作答", "without_explanation": True,
                               "question_ids": ["q1"] if question_ids is None else question_ids, **assessment}}

    def progress(self, *events):
        return {"knowledge": [{"id": "k1", "title": "知识点一", "evidence_history": list(events),
                               "review_status": "已安排"}],
                "mistakes": [], "next_session": {"key_facts": [], "connections": []}}

    def codes(self, progress, questions):
        return {warning["code"] for warning in accuracy_report(progress, questions)["warnings"]}

    def test_historical_answers_keep_due_reviews_and_queue(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "通用课程", "测试历史兼容", "Asia/Shanghai")
            write_text(root / "record.md", "历史学习记录的测试夹具")
            course = read_json(root, "data/course.json")
            progress = read_json(root, "data/progress.json")
            event = self.event()
            event.pop("assessment")
            progress["knowledge"] = self.progress(event)["knowledge"]
            progress["review_queue"] = [{"title": "先复查", "evidence": "原证据", "next_check": "下一次先做", "due": "2026-10-17"},
                                        {"title": "后复查", "evidence": "另一原证据", "next_check": "再做", "due": "2026-10-18"}]
            progress["periods"] = [{"id": "p1", "start": "2026-10-12", "end": "2026-10-18",
                                    "status": "待复盘", "planned_learning_dates": ["2026-10-16"], "review_plan": ["原复习安排"]}]
            progress["mistakes"] = [{"id": "m1", "date": "2026-10-16", "original": "历史原答",
                                     "correction": "历史订正", "review_status": "待复查", "evidence": "record.md"}]
            write_json(root, "data/progress.json", progress)
            write_json(root, "data/questions.json", {"items": [self.question()]})
            before = copy.deepcopy(progress)
            files = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            due = review_schedule(course, progress)
            outputs = render_outputs(root)
            report = validate(root, check_generated=False)
            view = knowledge_view(progress["knowledge"][0])
            self.assertTrue(report["ok"], report)
            self.assertIn(HISTORY_NOTICE, view["status"])
            self.assertIn("独立正确", view["status"])
            self.assertEqual(view["review_status"], "已安排")
            self.assertIn(HISTORY_NOTICE, outputs["index.html"])
            self.assertIn(HISTORY_NOTICE, outputs["review.html"])
            self.assertLess(outputs["review.html"].index("先复查"), outputs["review.html"].index("后复查"))
            self.assertIn("原复习安排", outputs["review.html"])
            self.assertEqual(review_schedule(course, progress), due)
            self.assertEqual(progress, before)
            self.assertEqual(files, {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()})
            self.assertEqual(report["mastery_basis"]["summary"], "无可统计依据")
            self.assertNotIn("UNCHECKED_SELF_AUTHORED", {w["code"] for w in report["accuracy_warnings"]})
            checked_question = self.question(check={"method": "另一种解法", "result": "一致"})
            self.assertEqual(mastery_basis(progress, [checked_question])["denominator"], 0)

    def test_self_authored_requires_minimal_independent_check(self):
        progress = self.progress(self.event())
        question = self.question()
        self.assertIn("UNCHECKED_SELF_AUTHORED", self.codes(progress, [question]))
        self.assertEqual(mastery_basis(progress, [question])["denominator"], 0)
        self.assertNotIn("作答：独立正确", knowledge_view(progress["knowledge"][0], {"q1": question})["status"])
        for method in ("工具复算", "另一种解法：逆向检查", "对照教材解析正文：资料甲，第2章，materials/parsed/资料甲.md",
                       "对照教材原页／官方答案：资料甲，第2章",
                       "对照教材原页／官方答案：官方题集，第3题及官方答案第8页"):
            question["independent_check"] = {"method": method, "result": "一致"}
            self.assertTrue(independently_checked(question))
            self.assertEqual(mastery_basis(progress, [question])["denominator"], 1)
            self.assertNotIn("UNCHECKED_SELF_AUTHORED", self.codes(progress, [question]))
        for check in (True, {}, {"method": "已检查", "result": "一致"},
                      {"method": "工具复算", "result": "不一致"}, {"method": "另一种解法", "result": "待核对"},
                      {"method": "工具复算", "result": True}):
            with self.subTest(check=check):
                question["independent_check"] = check
                self.assertEqual(mastery_basis(progress, [question])["denominator"], 0)
                self.assertIn("UNCHECKED_SELF_AUTHORED", self.codes(progress, [question]))

    def test_missing_assessment_after_earliest_event_or_mistake_is_not_historical(self):
        adopted = self.event("adopted")
        adopted["date"] = "2026-10-18"
        old, same_day, between, later = (self.event(name) for name in ("old", "same-day", "between", "later"))
        for event, day in ((old, "2026-10-16"), (same_day, "2026-10-17"),
                           (between, "2026-10-18"), (later, "2026-10-19")):
            event.pop("assessment")
            event["date"] = day
        progress = self.progress(later, adopted, old, same_day, between)
        assessment = copy.deepcopy(adopted["assessment"])
        assessment["grading_check"] = {"method": "重核依据", "result": "确认判错"}
        progress["mistakes"] = [{"id": "new", "date": "2026-10-17", "assessment": assessment},
                                {"id": "old", "date": "2026-10-16"},
                                {"id": "same-day", "date": "2026-10-17"},
                                {"id": "later", "date": "2026-10-19"}]
        before = copy.deepcopy(progress)
        report = accuracy_report(progress, [self.question(provenance="官方公开")])
        missing = [item for item in report["warnings"] if item["code"] == "MISSING_ASSESSMENT"]
        self.assertEqual({item["location"] for item in missing},
                         {"knowledge[k1].evidence_history[between]", "knowledge[k1].evidence_history[later]", "mistakes[later]"})
        self.assertTrue(all("2026-10-17" in item["message"] for item in missing))
        historical = next(item for item in report["warnings"] if item["code"] == "HISTORICAL_UNVERIFIED")
        self.assertIn("2 条作答事件", historical["message"])
        self.assertIn("2 条错题", historical["message"])
        self.assertEqual(progress, before)

    def test_missing_assessment_does_not_trigger_before_any_adoption(self):
        old, later = self.event("old"), self.event("later")
        for event in (old, later):
            event.pop("assessment")
        later["date"] = "2026-10-25"
        progress = self.progress(old, later)
        progress["mistakes"] = [{"id": "later", "date": "2026-10-26"}]
        report = accuracy_report(progress, [])
        self.assertNotIn("MISSING_ASSESSMENT", {item["code"] for item in report["warnings"]})
        historical = next(item for item in report["warnings"] if item["code"] == "HISTORICAL_UNVERIFIED")
        self.assertIn("2 条作答事件", historical["message"])
        self.assertIn("1 条错题", historical["message"])

    def test_missing_assessment_does_not_trigger_for_lecture(self):
        adopted, lecture = self.event("adopted"), self.event("lecture")
        lecture.pop("assessment")
        lecture.update(dimension="讲解", status="已讲解", date="2026-10-25")
        progress = self.progress(adopted, lecture)
        codes = self.codes(progress, [self.question(provenance="官方公开")])
        self.assertNotIn("MISSING_ASSESSMENT", codes)
        self.assertNotIn("HISTORICAL_UNVERIFIED", codes)

    def test_confirmed_key_fact_location_requires_named_source_and_position(self):
        for basis in ("已核对教材解析正文", "已对照教材原页", "来自官方题目答案"):
            for location in ("教材", "第2章", None, "资料甲, 第2章", "官方题集, 第3题"):
                with self.subTest(basis=basis, location=location):
                    progress = self.progress()
                    progress["next_session"]["key_facts"] = [{"content": "关键关系", "basis": basis, "location": location}]
                    codes = self.codes(progress, [])
                    self.assertNotIn("KEY_FACT_BASIS", codes)
                    self.assertEqual("KEY_FACT_LOCATION" in codes, location not in ("资料甲, 第2章", "官方题集, 第3题"))
        progress["next_session"]["key_facts"][0].update(basis="模型自己的知识，未核对", location="待定位")
        self.assertNotIn("KEY_FACT_LOCATION", self.codes(progress, []))

    def test_independent_check_accepts_both_colons_for_all_methods(self):
        progress = self.progress(self.event())
        for method, description in (("工具复算", "重新计算"), ("另一种解法", "逆向验证"),
                                    ("对照教材解析正文", "资料甲, 第2章, materials/parsed/资料甲.md"),
                                    ("对照教材原页／官方答案", "资料甲, 第2章")):
            for colon in ("：", ":"):
                with self.subTest(method=method, colon=colon):
                    question = self.question(check={"method": method + colon + description, "result": "一致"})
                    self.assertTrue(independently_checked(question))
                    self.assertEqual(mastery_basis(progress, [question])["denominator"], 1)
                    self.assertEqual(self.codes(progress, [question]), set())

    def test_reference_check_requires_named_source_and_location(self):
        progress = self.progress(self.event())
        for method in ("对照教材原页／官方答案", "对照教材原页／官方答案：", "对照教材原页／官方答案：资料甲",
                       "对照教材原页／官方答案：第2章", "对照教材原页／官方答案：资料甲, 待定位"):
            with self.subTest(method=method):
                question = self.question(check={"method": method, "result": "一致"})
                self.assertIn("REFERENCE_CHECK_LOCATION", self.codes(progress, [question]))
                self.assertEqual(mastery_basis(progress, [question])["denominator"], 0)
        for method in ("对照教材原页／官方答案：资料甲, 第十二页", "对照教材原页／官方答案: Manual A, p.12",
                       "对照教材原页／官方答案：资料甲.pdf#page=12"):
            with self.subTest(method=method):
                question = self.question(check={"method": method, "result": "一致"})
                self.assertNotIn("REFERENCE_CHECK_LOCATION", self.codes(progress, [question]))
                self.assertEqual(mastery_basis(progress, [question])["denominator"], 1)
                for result in ("不一致", "待核对"):
                    question["independent_check"]["result"] = result
                    self.assertEqual(mastery_basis(progress, [question])["denominator"], 0)
                    self.assertNotIn("REFERENCE_CHECK_LOCATION", self.codes(progress, [question]))

    def test_parsed_reference_requires_location_and_resolved_result(self):
        progress = self.progress(self.event())
        prefix = "对照教材解析正文"
        for details in ("", "：", "：资料甲", "：第2章", "：资料甲, 待定位"):
            with self.subTest(details=details):
                question = self.question(check={"method": prefix + details, "result": "一致"})
                self.assertFalse(independently_checked(question))
                self.assertIn("REFERENCE_CHECK_LOCATION", self.codes(progress, [question]))
                self.assertEqual(mastery_basis(progress, [question])["denominator"], 0)
        for result in ("一致", "待核对", "不一致"):
            with self.subTest(result=result):
                question = self.question(check={
                    "method": prefix + "：资料甲, 第2章, materials/parsed/资料甲.md",
                    "result": result,
                })
                self.assertNotIn("REFERENCE_CHECK_LOCATION", self.codes(progress, [question]))
                self.assertEqual(independently_checked(question), result == "一致")
                self.assertEqual(mastery_basis(progress, [question])["denominator"], int(result == "一致"))

    def test_validate_warns_about_reference_location_even_without_answers(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "通用课程", "对照概念依据", "Asia/Shanghai")
            question = self.question(check={"method": "对照教材原页／官方答案：资料甲", "result": "一致"})
            question["exposure"]["answered"] = False
            write_json(root, "data/questions.json", {"items": [question]})
            report = validate(root, check_generated=False)
            self.assertTrue(report["ok"], report)
            self.assertEqual({item["code"] for item in report["accuracy_warnings"]}, {"REFERENCE_CHECK_LOCATION"})
            question["independent_check"]["method"] += ", 第2章"
            write_json(root, "data/questions.json", {"items": [question]})
            self.assertEqual(validate(root, check_generated=False)["accuracy_warnings"], [])

    def test_unchecked_practice_does_not_replace_prior_conclusion(self):
        historical = self.event("old")
        historical.pop("assessment")
        current = self.event("new")
        current["date"] = "2026-10-17"
        progress = self.progress(historical, current)
        before = copy.deepcopy(progress)
        view = knowledge_view(progress["knowledge"][0], {"q1": self.question()})
        self.assertEqual(view["evidence"], [historical])
        self.assertEqual(view["practice"], [current])
        self.assertIn(HISTORY_NOTICE, view["status"])
        self.assertEqual(view["review_status"], "已安排")
        self.assertEqual(progress, before)

    def test_grading_recheck_only_for_mistakes_or_reasonable_disagreement(self):
        question = self.question(provenance="官方公开")
        event = self.event()
        progress = self.progress(event)
        self.assertNotIn("GRADING_RECHECK_MISSING", self.codes(progress, [question]))
        event["status"] = "未通过"
        self.assertNotIn("GRADING_RECHECK_MISSING", self.codes(progress, [question]))
        mistake = {"id": "m1", "assessment": copy.deepcopy(event["assessment"])}
        progress["mistakes"] = [mistake]
        self.assertIn("GRADING_RECHECK_MISSING", self.codes(progress, [question]))
        mistake["assessment"]["grading_check"] = {"method": "重新核对条件", "result": "确认判错"}
        self.assertNotIn("GRADING_RECHECK_MISSING", self.codes(progress, [question]))
        progress["mistakes"] = [{"id": "historical-mistake"}]
        self.assertNotIn("GRADING_RECHECK_MISSING", self.codes(progress, [question]))
        event["assessment"]["reasonable_disagreement"] = True
        self.assertIn("GRADING_RECHECK_MISSING", self.codes(progress, [question]))
        self.assertEqual(mastery_basis(progress, [question])["denominator"], 0)
        event["assessment"]["grading_check"] = {"method": "另一种解法", "result": "待核对"}
        self.assertNotIn("GRADING_RECHECK_MISSING", self.codes(progress, [question]))
        self.assertEqual(mastery_basis(progress, [question])["denominator"], 0)
        event["assessment"]["grading_check"]["result"] = "接受等价答案"
        self.assertEqual(mastery_basis(progress, [question])["denominator"], 1)

    def test_new_wrong_self_authored_question_warns_about_both_checks(self):
        progress = self.progress()
        progress["mistakes"] = [{"id": "m1", "assessment": self.event()["assessment"]}]
        self.assertTrue({"UNCHECKED_SELF_AUTHORED", "GRADING_RECHECK_MISSING"} <= self.codes(progress, [self.question()]))
        progress["mistakes"][0]["assessment"] = None
        self.assertIn("GRADING_RECHECK_MISSING", self.codes(progress, [self.question()]))

    def test_key_facts_connections_and_minimal_render_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "通用课程", "测试备课", "Asia/Shanghai")
            progress = read_json(root, "data/progress.json")
            plan = progress["next_session"]
            plan["objectives"] = ["解释关系及边界"]
            self.assertIn("KEY_FACTS_MISSING", self.codes(progress, []))
            plan["key_facts"] = [{"content": "关键关系"}, {"content": "关键条件", "basis": "已对照教材原页"}]
            plan["connections"] = [{"prior_knowledge": "已学关系", "similarities": "结构相似"}]
            codes = self.codes(progress, [])
            self.assertTrue({"KEY_FACT_BASIS", "KEY_FACT_LOCATION", "CONNECTION_FIELDS"} <= codes)
            plan["key_facts"].append({"basis": "推断", "location": "前提待核对"})
            self.assertIn("KEY_FACT_CONTENT", self.codes(progress, []))
            plan["key_facts"] = [{"content": "关键关系", "basis": "已对照教材原页", "location": "资料甲第2章"},
                                 {"content": "未核对条件", "basis": "模型自己的知识，未核对", "location": "待定位"}]
            plan["connections"][0]["limits"] = "仅结构相似，条件不同"
            self.assertEqual(self.codes(progress, []), set())
            write_json(root, "data/progress.json", progress)
            output = render_outputs(root)
            for value in ("本次关键事实", "资料甲第2章", "关联既有知识", "仅结构相似，条件不同"):
                self.assertIn(value, output["records/下次学习小纲.md"])
            self.assertIn("未核对条件", output["index.html"])
            self.assertIn("无可统计依据", output["学习上下文.md"])

    def test_pending_facts_survive_outline_replacement(self):
        old = {"content": "旧待查事实", "basis": "模型自己的知识，未核对", "location": "待定位"}
        inferred = {"content": "条件推断", "basis": "推断", "location": "前提尚待核对"}
        progress = self.progress()
        progress["pending_checks"] = [old]
        progress["next_session"]["key_facts"] = [old, inferred]
        self.assertEqual(pending_facts(progress), [old, inferred])
        progress["next_session"]["key_facts"] = []
        before = copy.deepcopy(progress)
        self.assertEqual(pending_facts(progress), [old])
        self.assertEqual(progress, before)

    def test_mastery_basis_uses_unique_actual_eligible_questions(self):
        questions = [self.question("self", check={"method": "工具复算", "result": "一致"}),
                     self.question("official", "官方公开"), self.question("past", "真题"),
                     self.question("recalled", "回忆"), self.question("unknown", "未知"),
                     self.question("adapted", "官方公开", {"method": "另一种解法", "result": "一致"}),
                     self.question("unused"), self.question("unchecked")]
        questions[5]["adapted"] = True
        progress = self.progress(*(self.event(question["id"], [question["id"]]) for question in questions[:6]))
        progress["knowledge"][0]["evidence_history"] += [self.event("duplicate", ["self"]),
                                                            self.event("practice", ["unchecked"], mode="练习")]
        result = mastery_basis(progress, questions)
        self.assertEqual(result["denominator"], 6)
        self.assertEqual(result["self_authored"], 2)
        self.assertEqual(result["official_or_past"], 2)
        self.assertEqual(result["other"], 1)
        self.assertEqual(result["unknown"], 1)
        self.assertIn("2/6", result["summary"])
        self.assertIn("33.3%", result["summary"])

    def test_lecture_visible_explanation_and_practice_are_not_mastery(self):
        question = self.question(check={"method": "工具复算", "result": "一致"})
        lecture = self.event("lecture")
        lecture.update(dimension="讲解", status="已讲解")
        visible = self.event("visible", without_explanation=False)
        practice = self.event("practice", mode="练习")
        progress = self.progress(lecture, visible, practice)
        result = mastery_basis(progress, [question])
        self.assertEqual(result["summary"], "无可统计依据")
        self.assertIsNone(result["self_authored_ratio"])
        self.assertIn("教学活动，不计掌握依据", knowledge_view(progress["knowledge"][0])["status"])

    def test_closed_book_recall_records_only_gaps_without_a_question(self):
        event = self.event(question_ids=[], mode="闭卷复述", recall_gaps=["遗漏适用条件", "错误：把类比当等价"])
        event["status"] = "未通过"
        event["summary"] = "遗漏条件；混淆边界"
        progress = self.progress(event)
        self.assertEqual(self.codes(progress, []), set())
        self.assertEqual(assessment_state(event), "eligible")
        self.assertEqual(mastery_basis(progress, [])["summary"], "无可统计依据")
        event["assessment"]["recall_gaps"] = []
        event["status"] = "独立正确"
        event["summary"] = "闭卷复述无遗漏或错误"
        self.assertEqual(assessment_state(event), "eligible")
        event["assessment"].pop("recall_gaps")
        self.assertIn("RECALL_GAPS", self.codes(progress, []))
        self.assertEqual(assessment_state(event), "practice")

    def test_missing_question_link_does_not_claim_mastery(self):
        progress = self.progress(self.event(question_ids=["missing"]))
        self.assertIn("QUESTION_LINK", self.codes(progress, []))
        self.assertEqual(mastery_basis(progress, [])["denominator"], 0)
        progress["knowledge"][0]["evidence_history"][0]["assessment"]["question_ids"] = []
        self.assertIn("QUESTION_LINK", self.codes(progress, []))

    def test_unanswered_or_hinted_result_cannot_claim_independent_mastery(self):
        question = self.question(provenance="官方公开")
        progress = self.progress(self.event())
        question["exposure"]["answered"] = False
        self.assertIn("QUESTION_LINK", self.codes(progress, [question]))
        self.assertEqual(mastery_basis(progress, [question])["denominator"], 0)
        question["exposure"]["answered"] = True
        event = progress["knowledge"][0]["evidence_history"][0]
        event["assessment"]["mode"] = "提示后作答"
        self.assertIn("ASSESSMENT_FIELDS", self.codes(progress, [question]))
        self.assertEqual(mastery_basis(progress, [question])["denominator"], 0)
        event["status"] = "提示后正确"
        self.assertNotIn("ASSESSMENT_FIELDS", self.codes(progress, [question]))
        self.assertEqual(mastery_basis(progress, [question])["denominator"], 1)

    def test_incomplete_accuracy_fields_warn_without_breaking_render(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "通用课程", "处理未填字段", "Asia/Shanghai")
            write_text(root / "record.md", "作答夹具")
            progress = read_json(root, "data/progress.json")
            progress["knowledge"] = self.progress(self.event(mode=[]))["knowledge"]
            progress["next_session"]["key_facts"] = [{"content": "关系", "basis": {}}]
            progress["next_session"]["connections"] = None
            write_json(root, "data/progress.json", progress)
            write_json(root, "data/questions.json", {"items": [self.question()]})
            report = validate(root, check_generated=False)
            self.assertTrue(report["ok"], report)
            self.assertTrue({"KEY_FACT_BASIS", "CONNECTION_FIELDS", "ASSESSMENT_FIELDS"} <=
                            {warning["code"] for warning in report["accuracy_warnings"]})
            self.assertIn("待查事实", render_outputs(root)["index.html"])
    def test_accuracy_cli_validation_is_read_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "通用课程", "完整校验", "Asia/Shanghai")
            write_text(root / "record.md", "用户实际作答的测试夹具")
            progress = read_json(root, "data/progress.json")
            progress["knowledge"] = self.progress(self.event())["knowledge"]
            write_json(root, "data/progress.json", progress)
            write_json(root, "data/questions.json", {"items": [self.question(check={"method": "工具复算", "result": "一致"})]})
            for path, content in render_outputs(root).items():
                write_text(root / path, content)
            before = {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}
            command = [sys.executable, "-B", str(Path(__file__).with_name("validate.py")), "--root", str(root)]
            report = json.loads(subprocess.run(command, check=True, capture_output=True, text=True).stdout)
            self.assertTrue(report["ok"], report)
            self.assertEqual(report["accuracy_warnings"], [])
            self.assertEqual(report["mastery_basis"]["self_authored"], 1)
            self.assertEqual(before, {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()})


class ClassLogTests(unittest.TestCase):
    SCRIPTS = Path(__file__).resolve().parent

    def run_script(self, root, script, *args, check=True):
        command = [sys.executable, "-B", str(self.SCRIPTS / script), "--root", str(root), *args]
        return subprocess.run(command, check=check, capture_output=True, text=True)

    def project(self, temporary):
        root = Path(temporary)
        initialize(root, "通用课程", "记账测试", "Asia/Shanghai")
        self.run_script(root, "session_clock.py", "start", "--minutes", "30", "--reason", "用户明确本次30分钟", "--override-daily-budget")
        return root

    def test_review_clock_through_class_log(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "通用课程", "回顾分段", "Asia/Shanghai")
            self.run_script(root, "session_clock.py", "start", "--minutes", "30", "--review-minutes", "5")
            def log(*args):
                result = self.run_script(root, "record.py", "log", "teach", "--knowledge", "k",
                                         "--summary", "本段讲解", *args)
                return json.loads(result.stdout)["review"]
            self.assertTrue(log("--segment", "review")["active"])
            self.assertTrue(log()["active"])
            self.assertFalse(log("--segment", "mainline")["active"])
            self.assertEqual(json.loads(self.run_script(root, "session_clock.py", "status").stdout)["review"]["budget_seconds"], 300)

    def test_log_ticks_and_commit_is_idempotent_and_valid(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.project(temporary)
            logged = json.loads(self.run_script(root, "record.py", "log", "teach", "--knowledge", "k1", "--title", "概念甲",
                                                "--summary", "讲解概念甲的输入输出").stdout)
            self.assertEqual(logged["phase"], "learn")
            self.assertIn("下一计划日", logged["next_action"])
            self.run_script(root, "record.py", "log", "question", "--id", "q1", "--title", "题一", "--stem", "条件甲下求乙",
                            "--answer", "乙=2", "--knowledge", "k1", "--check", "工具复算：枚举|一致")
            self.run_script(root, "record.py", "log", "answer", "--knowledge", "k1", "--question", "q1", "--status", "当场订正",
                            "--summary", "起点用错，订正后正确", "--original", "乙=3", "--correction", "从当前状态起步",
                            "--grading-check", "工具复算：重新枚举|乙=2")
            self.run_script(root, "record.py", "log", "recall", "--knowledge", "k1")
            first = json.loads(self.run_script(root, "record.py", "commit").stdout)
            self.assertEqual(first["entries"], 4)
            progress_before = (root / "data/progress.json").read_bytes()
            again = json.loads(self.run_script(root, "record.py", "commit").stdout)
            self.assertEqual(again["changes"], 0)
            self.assertEqual(progress_before, (root / "data/progress.json").read_bytes())
            progress = read_json(root, "data/progress.json")
            questions = read_json(root, "data/questions.json")["items"]
            events = progress["knowledge"][0]["evidence_history"]
            self.assertEqual([event["dimension"] for event in events], ["讲解", "作答", "作答"])
            self.assertEqual(events[2]["assessment"]["recall_gaps"], [])
            self.assertEqual(progress["mistakes"][0]["original"], "乙=3")
            self.assertTrue(questions[0]["exposure"]["answered"])
            report = accuracy_report(progress, questions)
            self.assertEqual([w for w in report["warnings"] if w["code"] != "KEY_FACTS_MISSING"], [])
            self.assertEqual(validate_knowledge(root, progress["knowledge"]), [])

    def test_log_rejects_missing_checks_without_writing(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.project(temporary)
            failed = self.run_script(root, "record.py", "log", "question", "--id", "q1", "--title", "题", "--stem", "干",
                                     "--answer", "答", check=False)
            self.assertNotEqual(failed.returncode, 0)
            failed = self.run_script(root, "record.py", "log", "answer", "--knowledge", "k1", "--status", "未通过",
                                     "--summary", "错", "--original", "原答", check=False)
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse((root / "records/class-log").exists())

    def test_finish_before_budget_requires_user_stop(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.project(temporary)
            refused = self.run_script(root, "session_clock.py", "finish", "--reason", "本单元目标已完成", check=False)
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("--user-stop", refused.stderr)
            self.assertEqual(read_json(root, "data/session.json")["status"], "running")
            done = self.run_script(root, "session_clock.py", "finish", "--user-stop", "--reason", "用户：今天先到这里")
            self.assertEqual(json.loads(done.stdout)["status"], "ended")

    def test_deadline_cli_logs_validates_and_preserves_course(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "通用课程", "严格到点", "Asia/Shanghai")
            before = (root / "data/course.json").read_bytes()
            started = json.loads(self.run_script(root, "session_clock.py", "start", "--minutes", "2", "--end-mode", "deadline").stdout)
            self.assertEqual(started["end_mode"], "deadline")
            self.assertGreater(started["remaining_seconds"], 0)
            failed = self.run_script(root, "session_clock.py", "finish", "--reason", "本段已讲完", check=False)
            self.assertNotEqual(failed.returncode, 0)
            logged = json.loads(self.run_script(root, "record.py", "log", "teach", "--knowledge", "k1", "--title", "概念", "--summary", "输入输出关系").stdout)
            self.assertEqual(logged["end_mode"], "deadline")
            self.assertEqual(logged["elapsed_seconds"] + logged["remaining_seconds"], 120)
            self.run_script(root, "session_clock.py", "finish", "--user-stop", "--reason", "用户：今天先到这里")
            self.run_script(root, "record.py", "commit")
            self.run_script(root, "render.py", "build")
            report = json.loads(self.run_script(root, "validate.py").stdout)
            self.assertTrue(report["ok"], report)
            self.assertEqual((root / "data/course.json").read_bytes(), before)
            progress = read_json(root, "data/progress.json")
            self.assertEqual(progress["sessions"][-1]["end_mode"], "deadline")
            state = read_json(root, "data/session.json")
            state["closing_windows"]["stop_concepts_before_end_minutes"] = 1
            write_json(root, "data/session.json", state)
            self.assertFalse(validate(root)["ok"])

    def test_wrap_up_does_not_allow_unauthorized_early_finish(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = self.project(temporary)
            state = read_json(root, "data/session.json")
            start = datetime.fromisoformat(state["started_at"]) - timedelta(minutes=26)
            state["started_at"] = start.isoformat()
            state["deadline_at"] = (start + timedelta(minutes=30)).isoformat()
            write_json(root, "data/session.json", state)
            self.assertEqual(json.loads(self.run_script(root, "session_clock.py", "status").stdout)["phase"], "wrap_up")
            before = (root / "data/session.json").read_bytes()
            refused = self.run_script(root, "session_clock.py", "finish", "--reason", "进入总结窗口", check=False)
            self.assertNotEqual(refused.returncode, 0)
            self.assertEqual((root / "data/session.json").read_bytes(), before)

    def test_snapshot_reports_next_action_by_phase(self):
        session = transition({"status": "idle"}, "start", POLICY, START, minutes=60)
        self.assertIn("下一计划日", snapshot(session, POLICY, START)["next_action"])
        self.assertIn("立即收尾", snapshot(session, POLICY, START + timedelta(minutes=61))["next_action"])

    def test_daily_page_builds_toc_mistakes_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "通用课程", "记录页", "Asia/Shanghai")
            progress = read_json(root, "data/progress.json")
            progress["days"] = [{"date": "2026-10-16", "title": "测试日", "duration_seconds": 1800, "record": None}]
            progress["mistakes"] = [{"id": "m1", "date": "2026-10-16", "original": "原答甲", "correction": "订正乙",
                                     "assessment": {"grading_check": {"method": "工具复算", "result": "乙"}}}]
            write_json(root, "data/progress.json", progress)
            fragment = root / "fragment.html"
            write_text(fragment, "<h2>要点</h2><p>内容</p><h3>记忆办法</h3><p>口诀</p>")
            self.run_script(root, "render.py", "daily", "--date", "2026-10-16", "--content", str(fragment))
            page = (root / "records/2026-10-16学习要点、错题总结以及注意点.html").read_text(encoding="utf-8")
            self.assertIn('<a href="#s1">要点</a>', page)
            self.assertIn('id="mistakes"', page)
            self.assertIn("原答甲", page)
            self.assertIn("实际用时 30分00秒", page)
            self.assertEqual(read_json(root, "data/progress.json")["days"][0]["record"],
                             "records/2026-10-16学习要点、错题总结以及注意点.html")
            self.assertTrue(validate(root)["ok"], validate(root))
            refused = self.run_script(root, "render.py", "daily", "--date", "2026-10-16", "--content", str(fragment), check=False)
            self.assertNotEqual(refused.returncode, 0)
            self.run_script(root, "render.py", "daily", "--date", "2026-10-16", "--content", str(fragment), "--replace")


class DepthPlanTests(unittest.TestCase):
    def fixture(self, level="了解"):
        policy = {"enabled": True,
                  "groups": [{"id": "group", "title": "基础范围", "minutes": 60}],
                  "topics": [{"id": "topic", "group_id": "group", "title": "一个连贯主题",
                              "outline_object": "基础原理", "outline_verb": level,
                              "outline_source": "资料甲第2节", "level": level}]}
        plan = {"available_minutes": 60, "overhead_minutes": 5,
                "items": [{"topic_id": "topic", "phase": "first_pass", "minutes": 15,
                           "lectures": 1, "exercises": 1, "goal": "识别本例的输入输出",
                           "stop_when": "达到目标或任一上限后转下一主题"}]}
        return {"depth_policy": policy}, {"next_session": {"depth_plan": plan}}

    def test_legacy_and_defaults_are_read_only(self):
        self.assertEqual(validate_depth_plan({}, {"next_session": {}}), [])
        self.assertEqual(depth_markdown({}, {"next_session": {}}), [])
        course, progress = self.fixture()
        before = copy.deepcopy((course, progress, DEFAULT_LEVELS))
        self.assertEqual(validate_depth_plan(course, progress), [])
        self.assertIn("资料甲第2节", "\n".join(depth_markdown(course, progress)))
        self.assertEqual((course, progress, DEFAULT_LEVELS), before)

    def test_split_topics_cannot_exceed_parent_budget(self):
        course, progress = self.fixture()
        policy = course["depth_policy"]
        policy["groups"][0]["minutes"] = 15
        other = copy.deepcopy(policy["topics"][0])
        other["id"] = "other"
        policy["topics"].append(other)
        self.assertTrue(any("父级预算" in error for error in validate_depth_plan(course, progress)))

    def test_duplicate_items_share_limits_and_prior_usage(self):
        course, progress = self.fixture()
        plan = progress["next_session"]["depth_plan"]
        item = plan["items"][0]
        item.update(minutes=3, lectures=0, exercises=0,
                    used_before=dict(minutes=10, lectures=1, exercises=1, sessions=1, source="records/class-log/旧日.jsonl"))
        other = copy.deepcopy(item)
        other["minutes"] = 2
        plan["items"].append(other)
        self.assertEqual(validate_depth_plan(course, progress), [])
        other["minutes"] = 3
        self.assertTrue(any("累计超过" in error for error in validate_depth_plan(course, progress)))
        other["minutes"] = 2
        other["used_before"]["source"] = "另一个出处"
        self.assertTrue(any("快照不一致" in error for error in validate_depth_plan(course, progress)))

    def test_independent_task_and_lecture_caps(self):
        for field, value in (("lectures", 2), ("exercises", 2), ("minutes", 16)):
            with self.subTest(field=field):
                course, progress = self.fixture()
                progress["next_session"]["depth_plan"]["items"][0][field] = value
                self.assertTrue(any("累计超过" in error for error in validate_depth_plan(course, progress)))

    def test_mapping_and_custom_limits_need_reasons(self):
        course, progress = self.fixture("熟悉")
        topic = course["depth_policy"]["topics"][0]
        topic["outline_verb"] = "理解"
        self.assertTrue(any("mapping_reason" in error for error in validate_depth_plan(course, progress)))
        topic["mapping_reason"] = "保留原词，暂用熟悉档的资源上限"
        self.assertEqual(validate_depth_plan(course, progress), [])
        course["depth_policy"]["levels"] = {"熟悉": {"minutes": 30}}
        self.assertTrue(any("override_reason" in error for error in validate_depth_plan(course, progress)))
        course["depth_policy"]["override_reason"] = "用户指定较长的本课程主题窗口"
        self.assertEqual(validate_depth_plan(course, progress), [])

    def test_review_is_separate_bounded_and_conditional(self):
        course, progress = self.fixture()
        item = progress["next_session"]["depth_plan"]["items"][0]
        item.update(phase="practice", minutes=10, lectures=0)
        self.assertTrue(any("复查须有" in error for error in validate_depth_plan(course, progress)))
        item["review_reason"] = "原独立题有误，核查该断点"
        self.assertEqual(validate_depth_plan(course, progress), [])
        item["minutes"] = 11
        self.assertTrue(any("单次复查" in error for error in validate_depth_plan(course, progress)))
        item["minutes"] = 10
        progress["next_session"]["depth_plan"]["items"].append(copy.deepcopy(item))
        self.assertTrue(any("累计超过" in error for error in validate_depth_plan(course, progress)))

    def test_day_packing_and_malformed_fields(self):
        course, progress = self.fixture()
        plan = progress["next_session"]["depth_plan"]
        plan["available_minutes"] = 19
        self.assertTrue(any("本次可用" in error for error in validate_depth_plan(course, progress)))
        for value in (True, -1, float("nan"), float("inf"), "15", None):
            with self.subTest(value=value):
                course, progress = self.fixture()
                progress["next_session"]["depth_plan"]["items"][0]["minutes"] = value
                self.assertTrue(validate_depth_plan(course, progress))
        for field, value in (("groups", {}), ("topics", [None]), ("levels", [])):
            with self.subTest(field=field):
                course, progress = self.fixture()
                course["depth_policy"][field] = value
                self.assertTrue(validate_depth_plan(course, progress))

    def test_full_project_render_and_validation_in_temporary_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "临时课程", "深度预算验证", "Asia/Shanghai")
            configured, planned = self.fixture()
            course = read_json(root, "data/course.json")
            progress = read_json(root, "data/progress.json")
            course.update(configured)
            progress["next_session"].update(planned["next_session"])
            write_json(root, "data/course.json", course)
            write_json(root, "data/progress.json", progress)
            before = {name: (root / name).read_bytes() for name in ("data/course.json", "data/progress.json", "data/session.json")}
            outputs = render_outputs(root)
            outline = outputs["records/下次学习小纲.md"]
            self.assertIn("教学深度与额度", outline)
            self.assertIn("一个连贯主题", outline)
            self.assertIn("累计上限 15分／1讲／1题", outline)
            self.assertIn("基础范围≤60分钟", outline)
            self.assertIn("达到目标或任一上限", outline)
            for name, content in outputs.items():
                write_text(root / name, content)
            report = validate(root)
            self.assertTrue(report["ok"], report)
            self.assertEqual(before, {name: (root / name).read_bytes() for name in before})


    def test_module_group_budget_reconciles_against_daily_plan_and_topic_ids(self):
        course, progress = self.fixture()
        course["planning"] = {"status": "active", "effective_date": "2026-10-16", "deadline_date": "2026-10-17", "deadline_basis": "用户选定"}
        course["stages"] = [{"title": "阶段一", "goal": "入门", "status": "进行中", "planned_start": "2026-10-16", "planned_end": "2026-10-17"}]
        course["modules"] = [{"id": "M1", "title": "基础", "topics": ["主题"], "status": "进行中", "planned_start": "2026-10-16", "planned_end": "2026-10-17"}]
        course["daily_plan"] = [
            {"date": "2026-10-16", "minutes": 30, "module_id": "M1", "focus": "核心", "outcome": "完成", "topic_ids": ["topic"]},
            {"date": "2026-10-17", "minutes": 0, "module_id": None, "focus": "休息", "outcome": "无"},
        ]
        course["depth_policy"]["groups"][0]["module_id"] = "M1"
        self.assertTrue(any("超过每日简纲可用分钟" in e for e in validate_depth_plan(course, progress)))
        course["planning"]["capacity_issues"] = ["M1 预算超出 30 分钟，压缩扩展例"]
        self.assertEqual(validate_depth_plan(course, progress), [])
        course["daily_plan"][0]["topic_ids"] = ["missing_topic"]
        self.assertTrue(any("topic_ids 包含无效主题" in e for e in validate_depth_plan(course, progress)))

    def test_realtime_topic_quota_commit_aggregation_and_first_pass_seal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            initialize(root, "配额闭环", "防卡在单个小目标", "Asia/Shanghai")
            configured, planned = self.fixture("了解")
            course = read_json(root, "data/course.json")
            progress = read_json(root, "data/progress.json")
            course.update(configured)
            progress["next_session"].update(planned["next_session"])
            write_json(root, "data/course.json", course)
            write_json(root, "data/progress.json", progress)

            cmd = lambda script, *args: subprocess.run(
                [sys.executable, "-B", str(Path(__file__).with_name(script)), "--root", str(root), *args],
                check=True, capture_output=True, text=True,
            )
            cmd("session_clock.py", "start", "--minutes", "30", "--reason", "用户明确30分钟", "--override-daily-budget")
            res1 = json.loads(cmd("record.py", "log", "teach", "--knowledge", "topic", "--title", "主题一",
                                  "--summary", "讲完主干", "--topic", "topic", "--phase", "first_pass").stdout)
            self.assertTrue(res1["topic_quota"]["quota_reached"])
            self.assertIn("已达到配额上限", res1["next_action"])
            cmd("record.py", "log", "question", "--id", "q1", "--title", "题一", "--stem", "判断",
                "--answer", "对", "--knowledge", "topic", "--check", "工具复算：核对|一致",
                "--topic", "topic", "--phase", "first_pass")
            cmd("record.py", "log", "answer", "--knowledge", "topic", "--question", "q1",
                "--status", "未通过", "--summary", "概念混淆，保留缺口转出",
                "--original", "错", "--grading-check", "工具复算：核对|对",
                "--topic", "topic", "--phase", "first_pass", "--close-first-pass")
            committed = json.loads(cmd("record.py", "commit").stdout)
            self.assertGreater(committed["changes"], 0)
            again = json.loads(cmd("record.py", "commit").stdout)
            self.assertEqual(again["changes"], 0)

            progress = read_json(root, "data/progress.json")
            usage = progress["depth_usage"]["topic::first_pass"]
            self.assertEqual(usage["totals"]["lectures"], 1)
            self.assertEqual(usage["totals"]["exercises"], 1)
            self.assertEqual(usage["totals"]["sessions"], 1)
            self.assertTrue(usage["closed"])
            self.assertTrue(progress["knowledge"][0]["first_pass_closed"])
            self.assertEqual(validate_knowledge(root, progress["knowledge"]), [])

            # Sealed first_pass cannot be scheduled as first_pass again
            errors = validate_depth_plan(course, progress)
            self.assertTrue(any("首轮主线已封口" in e for e in errors), errors)

            # Unsealing for test: underreporting used_before is rejected
            progress["depth_usage"]["topic::first_pass"]["closed"] = False
            progress["knowledge"][0]["first_pass_closed"] = False
            errors = validate_depth_plan(course, progress)
            self.assertTrue(any("须填写 used_before" in e for e in errors), errors)
            progress["next_session"]["depth_plan"]["items"][0]["used_before"] = {
                "minutes": 0, "lectures": 0, "exercises": 0, "sessions": 0, "source": "records/class-log/test.jsonl"
            }
            errors = validate_depth_plan(course, progress)
            self.assertTrue(any("used_before 低于已归档历史消耗" in e for e in errors), errors)

    def test_schedule_warnings_for_overdue_module_and_review_backlog(self):
        from validate import schedule_warnings
        course = {
            "planning": {"status": "active", "effective_date": "2026-10-10", "deadline_date": "2026-10-20", "deadline_basis": "考试日"},
            "modules": [{"id": "M1", "title": "基础", "planned_start": "2026-10-10", "planned_end": "2026-10-15"}],
            "daily_plan": [{"date": "2026-10-18", "minutes": 30, "module_id": "M1", "focus": "继续", "outcome": "完成"}],
        }
        progress = {
            "current": {"module": "M1 基础"},
            "review_queue": [{"title": f"待查{i}"} for i in range(3)],
            "mistakes": [],
        }
        warnings = schedule_warnings(course, progress, START.date())
        self.assertTrue(any("MODULE_OVERDUE" in w for w in warnings), warnings)
        self.assertTrue(any("REVIEW_BACKLOG_HIGH" in w for w in warnings), warnings)

if __name__ == "__main__":
    unittest.main(verbosity=2)
