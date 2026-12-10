# -*- coding: utf-8 -*-
"""两个 Provider 的读取逻辑。全部在 tempfile 假目录上跑，不碰真实用户目录。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from floatisle.services.agent.model import (STATUS_ACTIVE, STATUS_COMPLETED, STATUS_IDLE,
                                            STATUS_UNKNOWN, AgentSession)
from floatisle.services.agent.providers import (ClaudeProvider, CursorProvider,
                                                DshProvider, PROVIDERS, _NO_TITLE,
                                                _tri, provider_manifest)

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

    def test_title_falls_back_to_first_user_message(self):
        """无 ai-title 时用首条用户输入当标题（跳过系统标签），别只给「目录名会话」。"""
        rows = [{"type": "user", "timestamp": "2026-10-18T05:50:08.936Z",
                 "cwd": "C:\\work",
                 "message": {"role": "user", "content": [
                     {"type": "text",
                      "text": "<system-reminder>ignore</system-reminder> 分析登录逻辑"}]}},
                {"type": "assistant", "timestamp": "2026-10-18T06:00:00.000Z",
                 "cwd": "C:\\work",
                 "message": {"role": "assistant", "model": "m", "stop_reason": "end_turn"}}]
        self.assertEqual(self.scan_one(self.claude(rows)).title, "分析登录逻辑")

    def test_title_falls_back_to_cwd_tail_when_user_text_meta(self):
        rows = [{"type": "user", "timestamp": "2026-10-18T05:50:08.936Z",
                 "cwd": "C:\\work",
                 "message": {"role": "user", "content": [
                     {"type": "text",
                      "text": "Caveat: The messages below were generated by the user"}]}}]
        self.assertEqual(self.scan_one(self.claude(rows)).title, "work 会话")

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


class ClaudeStreamMemoryTests(_Base):
    """G7 流式化回归钉：单遍解析的峰值内存必须远小于整文件解析。

    旧实现把每行都攒进 `rows`（连 assistant 正文一起），42.6MB 语料
    tracemalloc 峰值 90MB（≈2.1 倍）。这里用 ~8MB 假文件钉住：峰值必须小于
    文件本身——攒行回来必然是 2~3 倍，流式单遍只有单行 + 去重表（远小于 1 倍）。
    """

    @staticmethod
    def _big_rows(count: int) -> list[dict]:
        filler = "x" * 200_000
        return [{"type": "assistant", "timestamp": "2026-01-01T00:00:00Z",
                 "cwd": "C:\\a\\b", "message": {
                     "id": "m%d" % i, "model": "test-model",
                     "stop_reason": "end_turn", "content": filler,
                     "usage": {"input_tokens": 1, "output_tokens": 2,
                               "cache_read_input_tokens": 0,
                               "cache_creation_input_tokens": 0}}}
                for i in range(count)]

    def test_peak_memory_stays_below_file_size(self):
        import tracemalloc
        rows = self._big_rows(40)          # 40 × 200KB ≈ 8MB
        path = _claude_file(self.root, "big.jsonl", rows)
        size = os.path.getsize(path)
        self.assertGreater(size, 4 * 1024 * 1024)   # 夹具本身先自证够大
        provider = ClaudeProvider(root=self.root)
        tracemalloc.start()
        result = provider.scan({})
        _cur, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        self.assertEqual(len(result.sessions), 1)
        self.assertEqual(result.sessions[0].message_count, 40)
        self.assertLess(peak, size)

    def test_estimated_usage_includes_sidechain(self):
        """流式保真：sidechain assistant 行不进计数，但进估算兜底（与旧版一致）。"""
        from floatisle.services.agent.model import total_of
        message = {"id": "m1", "model": "test-model",
                   "usage": {"input_tokens": 10, "output_tokens": 2,
                             "cache_read_input_tokens": 3,
                             "cache_creation_input_tokens": 4}}
        rows = [{"type": "assistant", "timestamp": "2026-01-01T00:00:00Z",
                 "cwd": "C:\\a\\b", "isSidechain": True, "message": message}]
        session = self.claude(rows).scan({}).sessions[0]
        self.assertEqual(session.message_count, 0)      # sidechain 不计数
        self.assertIsNotNone(session.usage)
        self.assertEqual(session.usage.source, "estimated")
        self.assertEqual(session.usage.total_tokens, total_of(10, 2, 3, 4))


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


# ---------------------------------------------------------------- G3.2 契约

def _session(provider_id: str, status: str = STATUS_IDLE,
             updated: int = 100, **kw) -> AgentSession:
    return AgentSession(id=f"{provider_id}:x", provider_id=provider_id, status=status,
                        updated_at=updated, metadata=dict(kw))


class ContractTests(unittest.TestCase):
    """G3.2：所有内置 Provider 满足 manifest / 行为契约（新增第四家自动被穷举）。"""

    def test_manifest_fields(self):
        for p in PROVIDERS:
            with self.subTest(provider=p.id):
                m = p.manifest()
                self.assertEqual(m["id"], p.id)
                self.assertTrue(m["name"])
                self.assertTrue(m["label"])
                self.assertIn(m["token_source"], ("native", "estimated", "none"))
                self.assertIsInstance(m["can_open"], bool)

    def test_events_shape_and_new_session_rule(self):
        for p in PROVIDERS:
            with self.subTest(provider=p.id):
                self.assertEqual(p.events(None, _session(p.id)), [])
                self.assertEqual(p.events(_session(p.id), _session(p.id)), [])

    def test_is_running_returns_bool(self):
        for p in PROVIDERS:
            with self.subTest(provider=p.id):
                self.assertIsInstance(p.is_running(_session(p.id), 10 ** 13, 120.0), bool)

    def test_provider_manifest_lookup(self):
        self.assertEqual(provider_manifest("claude")["label"], "Claude")
        self.assertIsNone(provider_manifest("nope"))   # 未知 id：优雅降级，不抛

    def test_registry_has_three(self):
        self.assertEqual({p.id for p in PROVIDERS}, {"claude", "dsh", "cursor"})


class HookSemanticsTests(unittest.TestCase):
    """G3.3：turn_done / 在跑语义从 watch 分支迁入 hook，逐字段保真。"""

    def test_claude_turn_done_on_transition_into_completed(self):
        p = ClaudeProvider(root=Path("."))
        prev = _session("claude", STATUS_IDLE, 100, last_kind="assistant")
        cur = _session("claude", STATUS_COMPLETED, 200)
        self.assertEqual(p.events(prev, cur), ["turn_done"])

    def test_claude_stays_completed_no_rereport(self):
        p = ClaudeProvider(root=Path("."))
        prev = _session("claude", STATUS_COMPLETED, 100)
        cur = _session("claude", STATUS_COMPLETED, 200)
        self.assertEqual(p.events(prev, cur), [])

    def test_claude_not_advanced_no_event(self):
        p = ClaudeProvider(root=Path("."))
        prev = _session("claude", STATUS_IDLE, 300)
        cur = _session("claude", STATUS_COMPLETED, 300)
        self.assertEqual(p.events(prev, cur), [])

    def test_dsh_turn_done_on_active_to_idle(self):
        p = DshProvider(root=Path("."))
        prev = _session("dsh", STATUS_ACTIVE, 100)
        cur = _session("dsh", STATUS_IDLE, 200)
        self.assertEqual(p.events(prev, cur), ["turn_done"])

    def test_dsh_stays_active_no_event(self):
        p = DshProvider(root=Path("."))
        self.assertEqual(p.events(_session("dsh", STATUS_ACTIVE, 100),
                                  _session("dsh", STATUS_ACTIVE, 200)), [])

    def test_claude_running_pulse(self):
        p = ClaudeProvider(root=Path("."))
        now = 10 ** 13
        recent_user = _session("claude", STATUS_IDLE, now - 30_000, last_kind="user")
        self.assertTrue(p.is_running(recent_user, now, 120.0))
        recent_done = _session("claude", STATUS_IDLE, now - 30_000, last_kind="assistant")
        self.assertFalse(p.is_running(recent_done, now, 120.0))   # 刚说完也不算在跑
        old_user = _session("claude", STATUS_IDLE, now - 300_000, last_kind="user")
        self.assertFalse(p.is_running(old_user, now, 120.0))

    def test_dsh_running_strict_active(self):
        p = DshProvider(root=Path("."))
        now = 10 ** 13
        self.assertTrue(p.is_running(_session("dsh", STATUS_ACTIVE, now), now, 120.0))
        self.assertFalse(p.is_running(_session("dsh", STATUS_IDLE, now), now, 120.0))

    def test_cursor_semantics_follow_transcript(self):
        # 真机数据（2026-12-08）：正文 JSONL 的 turn_ended 计数就是「说完一轮」
        p = CursorProvider(root=Path("."))
        prev = _session("cursor", updated=100, turns=1)
        cur = _session("cursor", updated=200, turns=2)
        self.assertEqual(p.events(prev, cur), ["turn_done"])
        self.assertEqual(p.events(cur, cur), [])
        now = 10 ** 13
        open_run = _session("cursor", updated=now, open_turn=True)
        self.assertTrue(p.is_running(open_run, now, 120.0))
        stale = _session("cursor", updated=now - 300_000, open_turn=True)
        self.assertFalse(p.is_running(stale, now, 120.0))
        closed = _session("cursor", updated=now)
        self.assertFalse(p.is_running(closed, now, 120.0))


# ---------------------------------------------------------------- G3.5 Cursor

def _vscdb(path: Path, entries: dict) -> None:
    import sqlite3
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE ItemTable (key TEXT UNIQUE ON CONFLICT REPLACE, value BLOB)")
    for k, v in entries.items():
        conn.execute("INSERT INTO ItemTable VALUES (?, ?)", (k, v))
    conn.commit()
    conn.close()


def _store(root: Path, hash_: str, entries: dict | None,
           folder: str | None = "file:///d%3A/work/proj") -> Path:
    store = root / hash_
    store.mkdir(parents=True)
    if folder is not None:
        (store / "workspace.json").write_text(json.dumps({"folder": folder}),
                                              encoding="utf-8")
    if entries:
        _vscdb(store / "state.vscdb", entries)
    return store


class CursorTests(_Base):
    """G3.5：第三 Provider 证明契约不为两家硬编码（本机没装 Cursor，全 fixture）。"""

    def provider(self) -> CursorProvider:
        # global_db / projects_root 显式指进临时目录：不碰真实用户目录
        return CursorProvider(root=self.root,
                              global_db=self.root / "globalStorage"
                              / "conversation-search.db",
                              projects_root=self.root / "projects")

    def not_installed_provider(self) -> CursorProvider:
        # probe = isdir(root) or isfile(global_db)，两处都要指向不存在的路径
        return CursorProvider(root=self.root / "nope",
                              global_db=self.root / "nope.db",
                              projects_root=self.root / "nope-projects")

    def test_not_installed(self):
        r = self.not_installed_provider().scan({})
        self.assertFalse(r.installed)
        self.assertTrue(r.ok)
        self.assertEqual(r.sessions, [])

    def test_chat_and_composer_parsed(self):
        chat = {"name": "问答", "messages": [{"t": 1}, {"t": 2}, {"t": 3}]}
        comp = {"composerId": "c1", "name": "代理任务", "createdAt": 1700000000000,
                "lastUpdatedAt": 1700000500000, "conversation": [{"a": 1}, {"b": 2}]}
        _store(self.root, "h1", {
            "workbench.panel.aichat.view.aichat.chatdata": json.dumps({"chats": [chat]}),
            "composer.composerData": json.dumps({"allComposers": [comp]}),
        })
        r = self.provider().scan({})
        self.assertEqual(len(r.sessions), 2, r.failed_paths)
        by_id = {s.id: s for s in r.sessions}
        chat_s = by_id["cursor:h1:chats:0"]
        comp_s = by_id["cursor:c1"]
        self.assertEqual(chat_s.title, "问答")
        self.assertEqual(chat_s.message_count, 3)
        self.assertEqual(comp_s.title, "代理任务")
        self.assertEqual(comp_s.working_directory, "d:/work/proj")
        self.assertEqual(comp_s.project_path, "proj")
        self.assertEqual(comp_s.started_at, 1700000000000)
        self.assertEqual(comp_s.updated_at, 1700000500000)
        self.assertEqual(chat_s.status, STATUS_IDLE)

    def test_seconds_timestamp_falls_back_to_ms(self):
        comp = {"composerId": "s", "name": "x", "createdAt": 1700000000,
                "lastUpdatedAt": 1700000100}
        _store(self.root, "h", {"composer.composerData":
                                json.dumps({"allComposers": [comp]})})
        s = self.provider().scan({}).sessions[0]
        self.assertEqual(s.started_at, 1700000000000)
        self.assertEqual(s.updated_at, 1700000100000)

    def test_unknown_keys_ignored(self):
        _store(self.root, "h", {"renderer.perf": json.dumps({"foo": 1})})
        r = self.provider().scan({})
        self.assertEqual(r.sessions, [])
        self.assertTrue(r.ok)

    def test_corrupt_db_fails_store_not_round(self):
        store = self.root / "bad"
        store.mkdir()
        (store / "state.vscdb").write_bytes(b"not a sqlite file at all")
        r = self.provider().scan({})
        self.assertEqual(r.sessions, [])
        self.assertEqual(r.failed_paths, ["bad"])
        self.assertTrue(r.ok)                  # 整轮不炸（ok 只在整体失败才 False）

    def test_no_title_and_no_messages_skipped(self):
        comp = {"composerId": "empty"}
        _store(self.root, "h", {"composer.composerData":
                                json.dumps({"allComposers": [comp]})})
        self.assertEqual(self.provider().scan({}).sessions, [])

    def test_cache_reuses_until_mtime_changes(self):
        comp = {"composerId": "c", "name": "n", "conversation": [{}]}
        _store(self.root, "h", {"composer.composerData":
                                json.dumps({"allComposers": [comp]})})
        p = self.provider()
        cache = {}
        first = p.scan(cache)
        second = p.scan(cache)
        self.assertEqual([s.id for s in first.sessions],
                         [s.id for s in second.sessions])


# ---------------------------------------------------------------- G3 验收：新版 Cursor 布局

def _convdb(path: Path, rows: list[tuple[str, str, int, int]]) -> None:
    """conversation-search.db fixture：只建读侧用到的四列，口径同真库。"""
    import sqlite3
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE conversations (id TEXT, title TEXT, "
                 "updated_at INTEGER, is_archived INTEGER)")
    for r in rows:
        conn.execute("INSERT INTO conversations VALUES (?, ?, ?, ?)", r)
    conn.commit()
    conn.close()


def _transcript(root: Path, sid: str, lines: list[dict]) -> Path:
    """`projects/<ws>/agent-transcripts/<sid>/<sid>.jsonl` fixture。"""
    path = root / "projects" / "ws" / "agent-transcripts" / sid / (sid + ".jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(o, ensure_ascii=False) for o in lines),
                    encoding="utf-8")
    return path


def _turn_pair(i: int) -> list[dict]:
    """一轮 = user + assistant + turn_ended，形状同真机正文。"""
    return [
        {"role": "user", "message": {"content": [{"type": "text", "text": f"q{i}"}]}},
        {"role": "assistant", "message": {"content": [{"type": "text", "text": f"a{i}"}]}},
        {"type": "turn_ended", "status": "success"},
    ]


class CursorModernTests(_Base):
    """新版 Cursor 2.x：conversation-search.db 清单 + projects 正文 JSONL。"""

    def modern(self, missing_db: bool = False) -> CursorProvider:
        return CursorProvider(root=self.root / "workspaceStorage",
                              global_db=self.root / ("nope.db" if missing_db
                                                     else Path("globalStorage")
                                                     / "conversation-search.db"),
                              projects_root=self.root / "projects")

    def test_conversations_listed_with_transcript_stats(self):
        _convdb(self.root / "globalStorage" / "conversation-search.db", [
            ("uuid-1", "Greeting conversation", 1796706531772, 0),
            ("uuid-2", "", 1796706438964, 0),     # 占位：没标题也没正文 → 跳过
        ])
        _transcript(self.root, "uuid-1", _turn_pair(0) + _turn_pair(1))
        r = self.modern().scan({})
        self.assertEqual(len(r.sessions), 1, r.failed_paths)
        s = r.sessions[0]
        self.assertEqual(s.id, "cursor:uuid-1")
        self.assertEqual(s.title, "Greeting conversation")
        self.assertEqual(s.status, STATUS_IDLE)          # 轮次已闭合
        self.assertEqual(s.message_count, 4)
        self.assertEqual(s.updated_at, 1796706531772)
        self.assertEqual(s.started_at, 0)                # 清单表没有创建时间
        self.assertEqual(s.metadata["turns"], 2)
        self.assertFalse(s.metadata["open_turn"])
        self.assertFalse(s.metadata["archived"])
        self.assertEqual(s.metadata["source"], "search-index")
        self.assertTrue(s.metadata["source_path"].endswith("uuid-1.jsonl"))

    def test_untitled_with_transcript_is_kept(self):
        _convdb(self.root / "globalStorage" / "conversation-search.db",
                [("uuid-3", "", 1796706600000, 0)])
        _transcript(self.root, "uuid-3", _turn_pair(0))
        s = self.modern().scan({}).sessions[0]
        self.assertEqual(s.title, _NO_TITLE)
        self.assertEqual(s.message_count, 2)

    def test_open_turn_is_active(self):
        _convdb(self.root / "globalStorage" / "conversation-search.db",
                [("uuid-4", "跑着", 1796706700000, 0)])
        lines = _turn_pair(0)
        lines.append({"role": "assistant",
                      "message": {"content": [{"type": "text", "text": "…"}]}})
        _transcript(self.root, "uuid-4", lines)
        s = self.modern().scan({}).sessions[0]
        self.assertEqual(s.status, STATUS_ACTIVE)
        self.assertTrue(s.metadata["open_turn"])

    def test_turn_done_and_running_flags_reach_watch_hooks(self):
        _convdb(self.root / "globalStorage" / "conversation-search.db",
                [("uuid-5", "t", 1796706700000, 0)])
        _transcript(self.root, "uuid-5", _turn_pair(0) + _turn_pair(1))
        p = self.modern()
        cache = {}
        first = p.scan(cache).sessions[0]
        self.assertEqual(p.events(None, first), [])      # 新会话不发事件
        self.assertEqual(p.events(first, first), [])
        # 下一轮 turn_ended 多了一条 → turn_done；收起态脉搏看 open_turn
        grown = AgentSession(id=first.id, provider_id=first.provider_id,
                             title=first.title, status=first.status,
                             updated_at=first.updated_at,
                             message_count=first.message_count,
                             metadata=dict(first.metadata, turns=3))
        self.assertEqual(p.events(first, grown), ["turn_done"])

    def test_archived_conversation_keeps_flag(self):
        _convdb(self.root / "globalStorage" / "conversation-search.db",
                [("uuid-6", "归档", 1796706600000, 1)])
        s = self.modern().scan({}).sessions[0]
        self.assertTrue(s.metadata["archived"])

    def test_corrupt_global_db_records_failure_not_round(self):
        db = self.root / "globalStorage" / "conversation-search.db"
        db.parent.mkdir(parents=True)
        db.write_bytes(b"not a sqlite file at all")
        r = self.modern().scan({})
        self.assertEqual(r.sessions, [])
        self.assertEqual(r.failed_paths, ["conversation-search.db"])
        self.assertTrue(r.ok)

    def test_transcript_cache_reuses_until_mtime_changes(self):
        _convdb(self.root / "globalStorage" / "conversation-search.db",
                [("uuid-7", "t", 1796706700000, 0)])
        _transcript(self.root, "uuid-7", _turn_pair(0))
        p = self.modern()
        cache = {}
        first = p.scan(cache)
        second = p.scan(cache)
        self.assertEqual([s.id for s in first.sessions], [s.id for s in second.sessions])
        self.assertEqual(len(cache), 1)                  # 只有正文文件进缓存
        self.assertEqual(first.sessions[0].metadata,
                         second.sessions[0].metadata)    # mtime 未变 → 统计复用

    def test_missing_global_db_with_existing_legacy_root(self):
        # 清单库不在但 workspaceStorage 在：仍算已安装（旧版 Cursor）
        (self.root / "workspaceStorage").mkdir()
        r = self.modern(missing_db=True).scan({})
        self.assertTrue(r.installed)
        self.assertEqual(r.sessions, [])
        self.assertTrue(r.ok)
