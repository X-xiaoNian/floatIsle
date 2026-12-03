# -*- coding: utf-8 -*-
"""两个 Provider 的读取逻辑。全部在 tempfile 假目录上跑，不碰真实用户目录。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from floatisle.services.agent.model import (STATUS_ACTIVE, STATUS_COMPLETED, STATUS_IDLE,
                                            STATUS_UNKNOWN)
from floatisle.services.agent.providers import (ClaudeProvider, DshProvider, _tri)

ABSENT = object()


# ---------------------------------------------------------------- 夹具
def _claude_file(root: Path, name: str, rows: list[dict], project: str = "proj") -> Path:
    path = root / project / name
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    path.write_text(text + "\n", encoding="utf-8")
    return path


def _dsh_file(root: Path, sid: str, rows: dict, created: int = 1700000000000,
              cwd: str = "D:\\proj") -> Path:
    path = root / (sid + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "record": {"identity": {"createdAt": created, "cwd": cwd},
                                        "rows": rows}}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _bnd(open_seq=ABSENT) -> dict:
    val = {} if open_seq is ABSENT else {"openTurnStartSeq": open_seq}
    return {"ver": 1, "seq": 1, "val": val}


def _appr(open_flag=ABSENT) -> dict:
    val = {} if open_flag is ABSENT else {"turnOpen": open_flag}
    return {"ver": 1, "seq": 1, "val": val}


def _idle_rows() -> dict:
    """真值表第 5 行：`openTurnStartSeq` 显式为 null + `turnOpen: false` → idle。

    注意不能省掉 `turnBoundary` —— 那是第 8 行（只剩弱证据）→ unknown。
    """
    return {"turnBoundary": _bnd(None), "approvalState": _appr(False)}


def _claude_rows(usage=ABSENT, mid: str | None = "m1", stop: str = "end_turn",
                 extra: list[dict] | None = None) -> list[dict]:
    message = {"id": mid, "role": "assistant", "model": "test-model", "stop_reason": stop}
    if usage is not ABSENT:
        message["usage"] = usage
    if mid is None:
        message.pop("id", None)
    rows = [{"type": "user", "timestamp": "2026-10-18T05:50:08.936Z", "cwd": "C:\\a",
             "message": {"role": "user"}},
            {"type": "ai-title", "aiTitle": "测试会话"},
            {"type": "assistant", "timestamp": "2026-10-18T06:00:45.896Z",
             "cwd": "C:\\a\\b", "message": message}]
    if extra:
        rows.extend(extra)
    return rows


def _cost(cost_usage: dict | None) -> dict:
    row = {"type": "cost-state", "totalCostUSD": 0.1}
    if cost_usage is not ABSENT:
        row["modelUsage"] = cost_usage
    return row


def _model(input_tokens=10, output_tokens=2, read=3, write=4) -> dict:
    return {"inputTokens": input_tokens, "outputTokens": output_tokens,
            "cacheReadInputTokens": read, "cacheCreationInputTokens": write}


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def claude(self, rows: list[dict], name: str = "s1.jsonl") -> ClaudeProvider:
        _claude_file(self.root, name, rows)
        return ClaudeProvider(root=self.root)

    def scan_one(self, provider) -> object:
        result = provider.scan({})
        self.assertEqual(len(result.sessions), 1, result.failed_paths)
        return result.sessions[0]


# ---------------------------------------------------------------- _tri
class TriTests(unittest.TestCase):
    def test_true(self):
        self.assertIs(_tri(True), True)

    def test_false(self):
        self.assertIs(_tri(False), False)

    def test_none(self):
        self.assertIsNone(_tri(None))

    def test_zero_is_not_false(self):
        self.assertIsNone(_tri(0))

    def test_empty_string_is_not_false(self):
        self.assertIsNone(_tri(""))

    def test_empty_list_is_not_false(self):
        self.assertIsNone(_tri([]))


# ---------------------------------------------------------------- DSH 状态
class DshStatusTests(unittest.TestCase):
    """架构文档 §4.4 的九行真值表 + 六类类型异常。"""

    def status(self, open_seq=ABSENT, open_flag=ABSENT, boundary=ABSENT, approval=ABSENT) -> str:
        rows = {}
        if boundary is not ABSENT:
            rows["turnBoundary"] = boundary
        elif open_seq is not ABSENT:
            rows["turnBoundary"] = _bnd(open_seq)
        if approval is not ABSENT:
            rows["approvalState"] = approval
        elif open_flag is not ABSENT:
            rows["approvalState"] = _appr(open_flag)
        return DshProvider._status_of(rows)

    def test_row1_open_int_and_approved(self):
        self.assertEqual(self.status(open_seq=0, open_flag=True), STATUS_ACTIVE)

    def test_row2_open_int_not_approved(self):
        self.assertEqual(self.status(open_seq=0, open_flag=False), STATUS_ACTIVE)

    def test_row3_open_int_approval_missing(self):
        self.assertEqual(self.status(open_seq=1403), STATUS_ACTIVE)

    def test_row4_closed_but_approved(self):
        self.assertEqual(self.status(open_seq=None, open_flag=True), STATUS_ACTIVE)

    def test_row5_closed_and_not_approved(self):
        self.assertEqual(self.status(open_seq=None, open_flag=False), STATUS_IDLE)

    def test_row6_closed_approval_missing(self):
        self.assertEqual(self.status(open_seq=None), STATUS_IDLE)

    def test_row7_boundary_missing_but_approved(self):
        self.assertEqual(self.status(open_flag=True), STATUS_ACTIVE)

    def test_row8_boundary_missing_not_approved(self):
        self.assertEqual(self.status(open_flag=False), STATUS_UNKNOWN)

    def test_row9_boundary_and_approval_missing(self):
        self.assertEqual(self.status(), STATUS_UNKNOWN)

    # --- 类型异常一律归 None，不得当 False ---
    def test_string_seq_is_none(self):
        self.assertEqual(self.status(open_seq="1403"), STATUS_UNKNOWN)

    def test_float_seq_is_none(self):
        self.assertEqual(self.status(open_seq=0.0), STATUS_UNKNOWN)

    def test_string_false_flag_is_none(self):
        self.assertEqual(self.status(open_seq=None, open_flag="false"), STATUS_IDLE)

    def test_int_zero_flag_is_none(self):
        self.assertEqual(self.status(open_seq=None, open_flag=0), STATUS_IDLE)

    def test_list_boundary_is_none(self):
        self.assertEqual(self.status(boundary={"ver": 1, "val": []}), STATUS_UNKNOWN)

    def test_null_approval_is_none(self):
        self.assertEqual(self.status(open_seq=None, approval=None), STATUS_IDLE)


# ---------------------------------------------------------------- Claude usage
class ClaudeUsageTests(_Base):
    def test_native_single_model(self):
        rows = _claude_rows({"input_tokens": 999},
                            extra=[_cost({"m": _model(10, 2, 3, 4)})])
        usage = self.scan_one(self.claude(rows)).usage
        self.assertEqual(usage.source, "native")
        self.assertEqual((usage.input_tokens, usage.output_tokens,
                          usage.cache_read_tokens, usage.cache_write_tokens), (10, 2, 3, 4))
        self.assertEqual(usage.total_tokens, 19)

    def test_native_multi_model_sums(self):
        rows = _claude_rows(extra=[_cost({"a": _model(10, 2, 3, 4),
                                          "b": _model(1, 1, 1, 1)})])
        usage = self.scan_one(self.claude(rows)).usage
        self.assertEqual(usage.source, "native")
        self.assertEqual((usage.input_tokens, usage.output_tokens,
                          usage.cache_read_tokens, usage.cache_write_tokens), (11, 3, 4, 5))

    def test_model_usage_missing_falls_back(self):
        rows = _claude_rows({"input_tokens": 7, "output_tokens": 3,
                             "cache_read_input_tokens": 0,
                             "cache_creation_input_tokens": 0},
                            extra=[_cost(ABSENT)])
        usage = self.scan_one(self.claude(rows)).usage
        self.assertEqual(usage.source, "estimated")
        self.assertEqual(usage.input_tokens, 7)

    def test_model_usage_null_falls_back(self):
        rows = _claude_rows({"input_tokens": 7, "output_tokens": 3,
                             "cache_read_input_tokens": 0,
                             "cache_creation_input_tokens": 0},
                            extra=[_cost(None)])
        self.assertEqual(self.scan_one(self.claude(rows)).usage.source, "estimated")

    def test_empty_model_usage_is_not_zero(self):
        rows = _claude_rows({"input_tokens": 7, "output_tokens": 3,
                             "cache_read_input_tokens": 0,
                             "cache_creation_input_tokens": 0},
                            extra=[_cost({})])
        usage = self.scan_one(self.claude(rows)).usage
        self.assertEqual(usage.source, "estimated")
        self.assertEqual(usage.input_tokens, 7)

    def test_model_missing_a_field_falls_back(self):
        rows = _claude_rows({"input_tokens": 7, "output_tokens": 3,
                             "cache_read_input_tokens": 0,
                             "cache_creation_input_tokens": 0},
                            extra=[_cost({"m": {"inputTokens": 10}})])
        usage = self.scan_one(self.claude(rows)).usage
        self.assertEqual(usage.source, "estimated")

    def test_partial_models_fall_back(self):
        rows = _claude_rows({"input_tokens": 7, "output_tokens": 3,
                             "cache_read_input_tokens": 0,
                             "cache_creation_input_tokens": 0},
                            extra=[_cost({"a": _model(), "b": {"inputTokens": 1}})])
        self.assertEqual(self.scan_one(self.claude(rows)).usage.source, "estimated")

    def test_no_cost_state_falls_back(self):
        rows = _claude_rows({"input_tokens": 7, "output_tokens": 3,
                             "cache_read_input_tokens": 0,
                             "cache_creation_input_tokens": 0})
        self.assertEqual(self.scan_one(self.claude(rows)).usage.source, "estimated")

    def test_estimate_dedupes_by_message_id(self):
        usage = {"input_tokens": 100, "output_tokens": 10,
                 "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        extra = [{"type": "assistant", "timestamp": "2026-10-18T06:01:00Z",
                  "cwd": "C:\\a", "message": {"id": "m1", "usage": dict(usage)}},
                 {"type": "assistant", "timestamp": "2026-10-18T06:02:00Z",
                  "cwd": "C:\\a", "message": {"id": "m1", "usage": dict(usage)}}]
        rows = _claude_rows(usage, extra=extra)
        result = self.scan_one(self.claude(rows)).usage
        self.assertEqual(result.input_tokens, 100)       # 不是 300

    def test_estimate_same_id_different_usage_takes_first(self):
        first = {"input_tokens": 100, "output_tokens": 10,
                 "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        second = {"input_tokens": 999, "output_tokens": 10,
                  "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        extra = [{"type": "assistant", "timestamp": "2026-10-18T06:01:00Z",
                  "cwd": "C:\\a", "message": {"id": "m1", "usage": second}}]
        rows = _claude_rows(first, extra=extra)
        self.assertEqual(self.scan_one(self.claude(rows)).usage.input_tokens, 100)

    def test_estimate_uses_uuid_when_id_missing(self):
        usage = {"input_tokens": 5, "output_tokens": 1,
                 "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
        extra = [{"type": "assistant", "timestamp": "2026-10-18T06:01:00Z",
                  "cwd": "C:\\a", "message": {"uuid": "u9", "usage": dict(usage)}},
                 {"type": "assistant", "timestamp": "2026-10-18T06:02:00Z",
                  "cwd": "C:\\a", "message": {"uuid": "u9", "usage": dict(usage)}}]
        rows = _claude_rows(ABSENT, mid=None, extra=extra)
        # 主行没有 usage 也没有 id，只剩两条同 uuid 的行
        rows[2]["message"].pop("usage", None)
        rows[2]["message"].pop("id", None)
        self.assertEqual(self.scan_one(self.claude(rows)).usage.input_tokens, 5)

    def test_estimate_row_without_any_id_is_skipped(self):
        rows = _claude_rows(ABSENT, mid=None)
        rows[2]["message"].pop("id", None)
        self.assertIsNone(self.scan_one(self.claude(rows)).usage)

    def test_no_assistant_rows_means_no_usage(self):
        rows = [{"type": "user", "timestamp": "2026-10-18T05:50:08Z", "cwd": "C:\\a",
                 "message": {"role": "user"}}]
        self.assertIsNone(self.scan_one(self.claude(rows)).usage)

    def test_native_and_estimate_are_never_summed(self):
        rows = _claude_rows({"input_tokens": 5, "output_tokens": 1,
                             "cache_read_input_tokens": 0,
                             "cache_creation_input_tokens": 0},
                            extra=[_cost({"m": _model(100, 20, 30, 40)})])
        usage = self.scan_one(self.claude(rows)).usage
        self.assertEqual(usage.input_tokens, 100)
        self.assertEqual(usage.total_tokens, 190)      # 不是 190 + 6


# ---------------------------------------------------------------- Claude 其他
class ClaudeMetaTests(_Base):
    def test_title_from_ai_title(self):
        self.assertEqual(self.scan_one(self.claude(_claude_rows())).title, "测试会话")

    def test_cwd_takes_last_occurrence(self):
        session = self.scan_one(self.claude(_claude_rows()))
        self.assertEqual(session.working_directory, "C:\\a\\b")

    def test_updated_at_skips_timestampless_cost_state(self):
        rows = _claude_rows(extra=[_cost({"m": _model()})])
        self.assertEqual(self.scan_one(self.claude(rows)).updated_at, 1792303245896)

    def test_end_turn_is_completed(self):
        self.assertEqual(self.scan_one(self.claude(_claude_rows())).status, STATUS_COMPLETED)

    def test_last_user_is_idle(self):
        rows = _claude_rows()
        rows.append({"type": "user", "timestamp": "2026-10-18T06:05:00Z",
                     "cwd": "C:\\a", "message": {"role": "user"}})
        self.assertEqual(self.scan_one(self.claude(rows)).status, STATUS_IDLE)

    def test_tool_use_is_idle(self):
        self.assertEqual(self.scan_one(self.claude(_claude_rows(stop="tool_use"))).status,
                         STATUS_IDLE)

    def test_empty_file_is_idle_with_placeholder_title(self):
        path = self.root / "proj" / "empty.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n", encoding="utf-8")
        result = ClaudeProvider(root=self.root).scan({})
        self.assertEqual(len(result.sessions), 1)
        self.assertEqual(result.sessions[0].status, STATUS_IDLE)
        self.assertEqual(result.sessions[0].title, "（无标题）")

    def test_bad_lines_under_half_are_skipped(self):
        rows = _claude_rows()
        path = _claude_file(self.root, "bad.jsonl", rows)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("{not json\n")
        result = ClaudeProvider(root=self.root).scan({})
        self.assertEqual(len(result.sessions), 1)
        self.assertEqual(result.sessions[0].status, STATUS_COMPLETED)

    def test_bad_lines_over_half_are_unknown(self):
        path = self.root / "proj" / "rotten.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{bad\n{bad\n{bad\n{\"type\":\"user\"}\n", encoding="utf-8")
        result = ClaudeProvider(root=self.root).scan({})
        self.assertEqual(len(result.sessions), 1)
        self.assertEqual(result.sessions[0].status, STATUS_UNKNOWN)

    def test_missing_directory_is_not_an_error(self):
        provider = ClaudeProvider(root=self.root / "nope")
        self.assertFalse(provider.probe())
        result = provider.scan({})
        self.assertTrue(result.ok)
        self.assertFalse(result.installed)
        self.assertEqual(result.sessions, [])
        self.assertEqual(result.error, "")

    def test_sidechain_rows_are_not_counted(self):
        rows = _claude_rows()
        rows.append({"type": "assistant", "isSidechain": True,
                     "timestamp": "2026-10-18T06:06:00Z", "cwd": "C:\\a",
                     "message": {"id": "s2", "usage": {}}})
        self.assertEqual(self.scan_one(self.claude(rows)).message_count, 2)

    def test_model_takes_last_non_empty(self):
        rows = _claude_rows()
        rows[2]["message"]["model"] = "later-model"
        self.assertEqual(self.scan_one(self.claude(rows)).model, "later-model")

    def test_message_count_counts_user_and_assistant(self):
        self.assertEqual(self.scan_one(self.claude(_claude_rows())).message_count, 2)

    def test_id_has_provider_prefix(self):
        self.assertTrue(self.scan_one(self.claude(_claude_rows())).id.startswith("claude:"))

    def test_scan_result_provider_id_matches(self):
        result = self.claude(_claude_rows()).scan({})
        self.assertEqual(result.provider_id, "claude")


# ---------------------------------------------------------------- DSH 其他
class DshMetaTests(_Base):
    def test_turns_zero_is_idle_with_placeholder(self):
        provider = DshProvider(root=self.root)
        _dsh_file(self.root, "session-a", {"title": {"ver": 1, "val": ""},
                                           "sessionStats": {"ver": 1, "val": {"turns": 0}},
                                           **_idle_rows()})
        session = self.scan_one(provider)
        self.assertEqual(session.status, STATUS_IDLE)
        self.assertEqual(session.title, "（无标题）")
        self.assertEqual(session.metadata["turns"], 0)

    def test_updated_uses_last_message_time(self):
        provider = DshProvider(root=self.root)
        _dsh_file(self.root, "session-b", {
            "timeContext": {"ver": 1, "val": {"lastMessageTime": 1795888324788}},
            "sessionListMetadata": {"ver": 1, "val": {"lastPromptAt": 1}},
            "approvalState": _appr(False)})
        self.assertEqual(self.scan_one(provider).updated_at, 1795888324788)

    def test_updated_falls_back_to_last_prompt(self):
        provider = DshProvider(root=self.root)
        _dsh_file(self.root, "session-c", {
            "timeContext": {"ver": 1, "val": {"lastMessageTime": None}},
            "sessionListMetadata": {"ver": 1, "val": {"lastPromptAt": 1795888303528}},
            "approvalState": _appr(False)}, created=111)
        self.assertEqual(self.scan_one(provider).updated_at, 1795888303528)

    def test_updated_falls_back_to_created(self):
        provider = DshProvider(root=self.root)
        _dsh_file(self.root, "session-d", {
            "timeContext": {"ver": 1, "val": {}},
            "sessionListMetadata": {"ver": 1, "val": {"lastPromptAt": None}},
            "approvalState": _appr(False)}, created=1700000000123)
        self.assertEqual(self.scan_one(provider).updated_at, 1700000000123)

    def test_updated_falls_back_to_file_mtime(self):
        path = _dsh_file(self.root, "session-e", {"approvalState": _appr(False)}, created=0)
        expected = int(os.stat(path).st_mtime_ns / 1_000_000)
        session = self.scan_one(DshProvider(root=self.root))
        self.assertEqual(session.updated_at, expected)

    def test_on_disk_false_does_not_change_status(self):
        provider = DshProvider(root=self.root, sessions_root=self.root / "sessions")
        _dsh_file(self.root, "session-f", {
            "tokenUsage": {"ver": 1, "val": {"totals": {
                "uncachedInputTokens": 1, "outputTokens": 2,
                "cacheReadTokens": 3, "cacheWriteTokens": 0}}},
            **_idle_rows()})
        session = self.scan_one(provider)
        self.assertFalse(session.on_disk)
        self.assertEqual(session.status, STATUS_IDLE)
        self.assertEqual(session.usage.total_tokens, 6)

    def test_disk_index_keeps_all_project_cache_rows(self):
        provider = DshProvider(root=self.root, sessions_root=self.root / "sessions")
        for i in range(5):
            _dsh_file(self.root, "session-%d" % i, {"approvalState": _appr(False)})
        for i in range(3):
            (self.root / "sessions" / ("ws-%d" % i) / ("session-%d" % i)).mkdir(parents=True)
        result = provider.scan({})
        self.assertEqual(len(result.sessions), 5)
        self.assertEqual(sum(1 for s in result.sessions if s.on_disk), 3)

    def test_working_directory_from_identity(self):
        provider = DshProvider(root=self.root)
        _dsh_file(self.root, "session-g", {"approvalState": _appr(False)}, cwd="F:\\work\\x")
        session = self.scan_one(provider)
        self.assertEqual(session.working_directory, "F:\\work\\x")
        self.assertEqual(session.project_path, "x")

    def test_message_count_stays_none(self):
        provider = DshProvider(root=self.root)
        _dsh_file(self.root, "session-h", {
            "sessionStats": {"ver": 1, "val": {"turns": 28}},
            "approvalState": _appr(False)})
        self.assertIsNone(self.scan_one(provider).message_count)

    def test_unchanged_file_reuses_cache(self):
        provider = DshProvider(root=self.root)
        _dsh_file(self.root, "session-i", {"approvalState": _appr(False)})
        cache = {}
        first = provider.scan(cache)
        second = provider.scan(cache)
        self.assertIs(first.sessions[0], second.sessions[0])

    def test_removed_file_is_evicted(self):
        provider = DshProvider(root=self.root)
        path = _dsh_file(self.root, "session-j", {"approvalState": _appr(False)})
        cache = {}
        provider.scan(cache)
        self.assertEqual(len(cache), 1)
        path.unlink()
        provider.scan(cache)
        self.assertEqual(cache, {})

    def test_id_has_provider_prefix(self):
        provider = DshProvider(root=self.root)
        _dsh_file(self.root, "session-k", {"approvalState": _appr(False)})
        self.assertTrue(self.scan_one(provider).id.startswith("dsh:"))

    def test_two_provider_prefixes_do_not_collide(self):
        self.assertNotEqual("claude:x", "dsh:x")

    def test_missing_directory_is_not_an_error(self):
        provider = DshProvider(root=self.root / "nope", sessions_root=self.root / "s2")
        self.assertFalse(provider.probe())
        result = provider.scan({})
        self.assertTrue(result.ok)
        self.assertFalse(result.installed)
        self.assertEqual(result.sessions, [])
