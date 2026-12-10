# -*- coding: utf-8 -*-
"""三个 Agent Provider：把磁盘上的会话记录读成 `AgentSession`。

对外暴露 `BaseProvider` / `ClaudeProvider` / `DshProvider` / `CursorProvider`
/ `PROVIDERS` 与 `ScanResult`。所有读取都限定在白名单目录内（见 `CLAUDE_ROOT`
/ `DSH_CACHE_ROOT` / `DSH_SESSIONS_ROOT` 与 CursorProvider 的默认根），**只读
不写**，且只用 `os.scandir()` 逐层枚举。

两个铁律：

1. `scan()` 绝不抛异常。任何 IO 错误都转成 `ScanResult` 的失败态，因为调用方是
   后台线程，抛出去会丢掉整轮刷新。
2. `probe()` 内部是 `os.path.isdir()` —— 一次 `stat` 系统调用，**只能在后台线程调**。

这个模块不碰界面也不联网：读失败只记进 `ScanResult.failed_paths` 并用 `crash.warn`
落盘。依赖只有 `os` / `json` / `datetime` / `pathlib` 与 `core.crash`（后者模块导入时
不碰 Qt），所以单测可以完全不起 Qt。
"""
from __future__ import annotations

import datetime
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from ...core import crash
from .model import (
    STATUS_ACTIVE,
    STATUS_COMPLETED,
    STATUS_IDLE,
    STATUS_UNKNOWN,
    AgentSession,
    AgentUsage,
    total_of,
)

# ---------------------------------------------------------------- 白名单目录
# 路径一律从 Path.home() 拼，不接受任何外部输入。改这三行之前先读
# docs/agent-provider-architecture.md 的 §2.4：白名单是唯一的安全边界。

CLAUDE_ROOT = Path.home() / ".claude" / "projects"
DSH_CACHE_ROOT = Path.home() / ".dsh" / "storages" / "session_projcache" / "sessions"
DSH_SESSIONS_ROOT = Path.home() / ".dsh" / "sessions"

_MAX_BAD_RATIO = 0.5      # 坏行超过一半就整条判 unknown
_NO_TITLE = "（无标题）"


def friendly_error(exc: BaseException) -> str:
    """把异常转成一句能上屏的话。原始异常只进 crash 日志。"""
    if isinstance(exc, PermissionError):
        return "没有读取权限"
    if isinstance(exc, FileNotFoundError):
        return "目录不存在"
    if isinstance(exc, OSError):
        return "文件读取失败"
    return "读取失败"


@dataclass
class ScanResult:
    """一次 Provider 扫描的结果。成功、失败、未安装走同一个结构。

    `error` 空串表示这一轮没有整体错误；`failed_paths` 记单条读失败的文件名
    （只进 crash 日志与淘汰判定，不上屏）；`installed=False` 表示目录不存在，
    属于正常情况，不是错误。
    """

    provider_id: str
    sessions: list[AgentSession] = field(default_factory=list)
    error: str = ""
    ok: bool = True
    installed: bool = True
    failed_paths: list[str] = field(default_factory=list)


class BaseProvider:
    """Provider 公共契约（G3.2）。

    **manifest（类属性声明）**：`id` / `name`（全名）/ `label`（徽标短名）/
    `can_open`（能否按会话打开）/ `token_source`（"native" | "estimated" |
    "none"）。页面经 `service.provider_meta()` 间接取，**不 import 本模块**
    （测试用假 Service 时不必背真 Provider）。

    **行为（方法声明）**：`probe()` / `scan()` 沿用铁律（scan 绝不抛、probe
    只能在后台调）；`events(prev, cur)` 声明「这轮该会话发生了什么」——
    turn_done 的判定语义是各家的领域知识（Claude 靠 stop_reason、DSH 靠
    turnBoundary），守望只做编排不再按 provider_id 分支；`is_running()`
    声明「在跑」的脉搏口径（收起态计数用）。
    """

    id: str = ""
    name: str = ""
    label: str = ""
    can_open: bool = False
    token_source: str = "none"

    def __init__(self, root: Path | None = None):
        # root 只为单测存在：测试传 tempfile 假目录，绝不读真实用户目录。
        self.root: Path = Path(root) if root is not None else self.default_root()

    def default_root(self) -> Path:
        raise NotImplementedError

    def probe(self) -> bool:
        """目录是否存在。内部是 `os.path.isdir` —— 一次 stat 系统调用，只能在后台线程调。"""
        return os.path.isdir(str(self.root))

    def scan(self, cache: dict) -> ScanResult:
        """穷举式扫描，绝不抛异常。内部先 `probe()`，未安装短路返回 `installed=False`。"""
        raise NotImplementedError

    def events(self, prev: AgentSession | None, cur: AgentSession) -> list[str]:
        """这一轮该会话的事件 kinds（如 "turn_done"）。

        prev 为 None 表示新出现的会话——守望约定新会话不发事件，直接返回 []。
        """
        return []

    def is_running(self, s: AgentSession, now_ms: int, window_s: float) -> bool:
        """「在跑」的脉搏口径（收起态计数用）。默认 False：不认识的别充数。"""
        return False

    def manifest(self) -> dict:
        """上屏要的最小元数据；未知 Provider 的优雅降级全靠 service 返回 None。"""
        return {"id": self.id, "name": self.name or self.id,
                "label": self.label or self.id, "can_open": bool(self.can_open),
                "token_source": str(self.token_source)}


# ---------------------------------------------------------------- 小工具


def _get(node, *path):
    """安全地按路径取值：中途遇到非 dict 就返回 None，不抛。"""
    cur = node
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _tri(value) -> bool | None:
    """三态布尔：只认 JSON 的 true / false，其余一律 None。

    字符串 `"false"`、整数 0、浮点 0.0、空列表这些看起来很"假"的值都归 None ——
    它们是类型错误，不是"关闭"。把类型错误当 False 会让会话状态凭空变成 idle。
    """
    if value is True:
        return True
    if value is False:
        return False
    return None


def _int(value) -> int | None:
    """只接受真正的整数（拒绝 bool 与字符串数字）。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _iso_ms(text) -> int:
    """ISO 8601 → 毫秒时间戳。解析不了就返回 0（页面会按"时间未知"排序）。"""
    s = str(text or "").strip()
    if not s:
        return 0
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        moment = datetime.datetime.fromisoformat(s)
    except ValueError:
        return 0
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.timezone.utc)
    try:
        return int(moment.timestamp() * 1000)
    except (OverflowError, OSError, ValueError):
        return 0


def _basename(path: str) -> str:
    return os.path.basename(str(path or ""))


def _user_text(message) -> str:
    """用户消息里第一段可读文本（跳过 tool_result / 系统标签行），限长。

    标题兜底用：无 ai-title 的历史会话光靠目录名只能得到「TH-CMS会话」这种
    没有信息量的标题；首条用户输入通常就是会话目的（"分析登录逻辑"）。
    """
    if isinstance(message, str):
        text = message
    elif isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    t = part.get("text")
                    if isinstance(t, str):
                        parts.append(t)
            text = " ".join(parts)
        else:
            return ""
    else:
        return ""
    text = re.sub(r"<system-reminder>.*?</system-reminder>", " ", text,
                  flags=re.S)                 # 整块系统提醒（含正文）不参与标题
    text = re.sub(r"<[^>]+>", " ", text)          # 其余标签只去壳保留内容
    text = " ".join(text.split())
    if not text:
        return ""
    low = text.lower()
    if low.startswith(("caveat:", "[request interrupted", "this session is being continued")):
        return ""
    return text[:40]


def _short_title(text: str, limit: int = 24) -> str:
    """用户首句 → 卡片标题：限长、去尾部标点。"""
    text = str(text or "").strip().rstrip(".,;:!?。，；：！？ ")
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "…"


class ClaudeProvider(BaseProvider):
    """读 `~/.claude/projects/<escaped>/<uuid>.jsonl`。

    每个 jsonl 是一个会话的完整事件流，一行一个 JSON。增量粒度是**文件级**：
    `(size, mtime_ns)` 都没变就直接复用上次解析出来的对象，零读取。

    不做尾读：标题（`ai-title`）与初始 cwd 都在文件头部，尾读拿不到。
    """

    id = "claude"
    name = "Claude Code"
    label = "Claude"
    can_open = True           # 终端 `claude --resume <id>` 可按会话直达
    token_source = "native"   # cost-state.modelUsage 官方聚合（缺时另有 estimated 兜底）

    def default_root(self) -> Path:
        return CLAUDE_ROOT

    def scan(self, cache: dict) -> ScanResult:
        result = ScanResult(provider_id=self.id)
        try:
            installed = self.probe()
        except OSError:
            installed = False
        result.installed = installed
        if not installed:
            return result

        try:
            projects = [e for e in os.scandir(str(self.root)) if e.is_dir()]
        except OSError as exc:
            crash.warn("agent/claude 枚举失败: %r" % (exc,))
            return ScanResult(provider_id=self.id, sessions=_cached(cache),
                              error=friendly_error(exc), ok=False)

        seen: set[str] = set()
        complete = True
        for project in projects:
            try:
                entries = [e for e in os.scandir(project.path)
                           if e.name.endswith(".jsonl") and e.is_file()]
            except OSError as exc:
                crash.warn("agent/claude 枚举失败: %s (%r)" % (project.name, exc))
                result.failed_paths.append(project.name)
                complete = False
                continue
            for entry in entries:
                path = entry.path
                seen.add(path)
                try:
                    stat = entry.stat()
                except OSError as exc:
                    crash.warn("agent/claude stat 失败: %s (%r)" % (entry.name, exc))
                    result.failed_paths.append(entry.name)
                    continue
                key = (int(stat.st_size), int(stat.st_mtime_ns))
                hit = cache.get(path)
                if hit is not None and (hit[0], hit[1]) == key:
                    result.sessions.append(hit[2])
                    continue
                try:
                    session = self._read_one(path, int(stat.st_size))
                except OSError as exc:
                    crash.warn("agent/claude 读取失败: %s (%r)" % (entry.name, exc))
                    result.failed_paths.append(entry.name)
                    if hit is not None:
                        session = hit[2]
                        session.metadata["stale"] = True
                        result.sessions.append(session)
                    continue
                if session is None:
                    continue
                cache[path] = (key[0], key[1], session)
                result.sessions.append(session)

        # 淘汰：只有"这一轮完整枚举且零失败"才允许删缓存项。任何一次读失败都
        # 可能意味着文件只是暂时读不到，删了下次回来就看不到历史了。
        if complete and not result.failed_paths:
            for path in [p for p in cache if p not in seen]:
                del cache[path]
        return result

    # ------------------------------------------------------------ 单文件解析
    def _read_one(self, path: str, size: int) -> AgentSession | None:
        """单遍流式解析（G7 内存收口）：正文只过一遍手、绝不攒整文件。

        旧实现把每行都 `rows.append(row)`（连 assistant 正文一起留），42.6MB
        语料 tracemalloc 峰值 90MB（≈2.1 倍）。凡是要留下的都收成小字段：
        标题 / cwd / 模型 / 首末时间戳 / 计数 / 末行语义 / 最后一条 cost-state；
        估算兜底只留 `message.id → usage` 去重表（usage 是六键小 dict，正文
        不留）。逐条语义与旧版逐位一致：sidechain 行不进计数与末行语义、但
        **进**估算兜底；cost-state 取最后一条；ai-title 取最后一条非空。
        """
        good = 0
        bad = 0
        title = ""
        first_user_text = ""
        cwd = ""
        model = ""
        started = 0
        updated = 0
        count = 0
        last_kind = ""
        last_stop = ""
        cost_row: dict | None = None
        est: dict[str, dict] = {}

        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    bad += 1
                    continue
                if not isinstance(row, dict):
                    continue
                good += 1
                kind = row.get("type")
                stamp = row.get("timestamp")
                if stamp:
                    ms = _iso_ms(stamp)
                    if ms:
                        if not started:
                            started = ms
                        if ms > updated:
                            updated = ms
                if kind == "ai-title":
                    text = row.get("aiTitle")
                    if isinstance(text, str) and text.strip():
                        title = text.strip()
                    continue
                if kind == "cost-state":
                    cost_row = row
                    continue
                if kind not in ("user", "assistant"):
                    continue
                row_cwd = row.get("cwd")
                if isinstance(row_cwd, str) and row_cwd:
                    cwd = row_cwd        # 取最后一次出现：会话中途可能换目录
                message = row.get("message")
                if kind == "assistant" and isinstance(message, dict):
                    # 估算兜底的去重输入：所有 assistant 行都算，sidechain 也是量
                    usage = message.get("usage")
                    if isinstance(usage, dict):
                        mid = message.get("id") or message.get("uuid") or row.get("uuid")
                        if isinstance(mid, str) and mid:
                            held = est.get(mid)
                            if held is None:
                                est[mid] = usage
                            elif held != usage:
                                crash.note("agent/claude 同 id 的 usage 不一致: %s" % mid)
                if row.get("isSidechain") is True:
                    continue
                if kind == "user" and not first_user_text:
                    first_user_text = _user_text(message)   # 标题兜底（会话目的）
                count += 1
                last_kind = kind
                if kind == "assistant" and isinstance(message, dict):
                    name = message.get("model")
                    if isinstance(name, str) and name:
                        model = name
                    stop = message.get("stop_reason")
                    last_stop = stop if isinstance(stop, str) else ""
        total_lines = good + bad
        if not good:
            # 空文件 / 全是坏行之外的纯空：是真的存在但没有任何消息的会话
            return AgentSession(id="claude:" + _stem(path), provider_id=self.id,
                                title=_NO_TITLE, status=STATUS_IDLE, on_disk=True,
                                metadata={"source_path": path, "file_size": size})
        if total_lines and bad / total_lines > _MAX_BAD_RATIO:
            crash.warn("agent/claude 坏行过多: %s (%d/%d)" % (_basename(path), bad, total_lines))
            return AgentSession(id="claude:" + _stem(path), provider_id=self.id,
                                status=STATUS_UNKNOWN, metadata={"source_path": path,
                                                                 "file_size": size})

        session_id = _stem(path)
        if not title:
            # 优先用首条用户输入当标题（会话目的），目录名兜底（"TH-CMS会话"）
            if first_user_text:
                title = _short_title(first_user_text)
            else:
                tail = os.path.basename(cwd.rstrip("\\/")) if cwd else ""
                title = tail + " 会话" if tail else _NO_TITLE
        if not cwd:
            cwd = _parent_dir_name(path)

        usage = _claude_native_usage(cost_row) or _claude_estimated_usage(est)
        if isinstance(cost_row, dict) and model:
            keys = cost_row.get("modelUsage")
            if isinstance(keys, dict) and len(keys) == 1:
                only = next(iter(keys))
                if isinstance(only, str) and only:
                    model = only

        if last_kind == "assistant":
            status = STATUS_COMPLETED if last_stop == "end_turn" else STATUS_IDLE
        else:
            status = STATUS_IDLE

        return AgentSession(
            id="claude:" + session_id,
            provider_id=self.id,
            title=title,
            project_path=_parent_dir_name(path),
            working_directory=cwd,
            model=model,
            status=status,
            started_at=started,
            updated_at=updated,
            message_count=count,
            usage=usage,
            on_disk=True,
            # last_kind / last_stop 是守望（docs/agent-watch/README.md）的判定输入：
            # 最后一行是 user 还是 assistant、end_turn 还停在 tool_use。属内部诊断
            # 字段，不上屏（model.py 的 metadata 约定）。
            metadata={"raw_id": session_id, "file_size": size, "source_path": path,
                      "last_kind": last_kind, "last_stop": last_stop},
        )

    # ---- G3.2 行为语义（原 watch.py 的 provider_id 分支，逐字段保真迁入） ----
    def events(self, prev: AgentSession | None, cur: AgentSession) -> list[str]:
        """updated_at 前进且状态**转入** completed（最后一行 assistant + end_turn）
        → turn_done。completed 停留期间文件补写（cost-state / ai-title）不重报。"""
        if prev is None:
            return []
        if cur.updated_at > prev.updated_at and cur.status == STATUS_COMPLETED \
                and prev.status != STATUS_COMPLETED:
            return ["turn_done"]
        return []

    def is_running(self, s: AgentSession, now_ms: int, window_s: float) -> bool:
        """Claude 永不产出 active：用「最近 window_s 内有更新且最后一行是 user」
        做脉搏近似——最后一行是 assistant 说明已经说完了，哪怕就在刚才。"""
        if s.metadata.get("last_kind") != "user":
            return False
        return bool(s.updated_at) and now_ms - s.updated_at <= window_s * 1000.0


class DshProvider(BaseProvider):
    """读 `~/.dsh/storages/session_projcache/sessions/<session-id>.json`。

    这些是 DSH 自己写的会话投影缓存，纯 JSON，整文件 `json.load()` 就是一次会话的
    全部元数据。真实会话体在 `~/.dsh/sessions/.../*.zstd`，Python 3.12 解不开，
    所以这里只 `stat()` 那一侧（不 open），用来判断会话是否还在磁盘上。

    不用 `~/.dsh/sessions/` 做主索引：磁盘上只有 61 条，缓存里有 77 条，
    反过来的话会丢掉 16 条历史会话。
    """

    id = "dsh"
    name = "DeepSeek Harness"
    label = "DSH"
    can_open = True           # 唤桌面应用到前台（无按会话直达，页面文案自会区分）
    token_source = "native"   # tokenUsage.totals

    def __init__(self, root: Path | None = None, sessions_root: Path | None = None):
        super().__init__(root)
        self.sessions_root: Path = Path(sessions_root) if sessions_root is not None \
            else DSH_SESSIONS_ROOT

    def default_root(self) -> Path:
        return DSH_CACHE_ROOT

    def scan(self, cache: dict) -> ScanResult:
        result = ScanResult(provider_id=self.id)
        try:
            installed = self.probe()
        except OSError:
            installed = False
        result.installed = installed
        if not installed:
            return result

        try:
            entries = [e for e in os.scandir(str(self.root))
                       if e.name.endswith(".json") and e.is_file()]
        except OSError as exc:
            crash.warn("agent/dsh 枚举失败: %r" % (exc,))
            return ScanResult(provider_id=self.id, sessions=_cached(cache),
                              error=friendly_error(exc), ok=False)

        disk_ids = self._disk_index()
        seen: set[str] = set()
        for entry in entries:
            path = entry.path
            seen.add(path)
            try:
                stat = entry.stat()
            except OSError as exc:
                crash.warn("agent/dsh stat 失败: %s (%r)" % (entry.name, exc))
                result.failed_paths.append(entry.name)
                continue
            mtime = int(stat.st_mtime_ns)
            hit = cache.get(path)
            if hit is not None and hit[0] == mtime:
                session = hit[2]
                session.on_disk = _stem(path) in disk_ids
                result.sessions.append(session)
                continue
            try:
                session = self._read_one(path, _stem(path), mtime, disk_ids)
            except (OSError, ValueError) as exc:
                crash.warn("agent/dsh 读取失败: %s (%r)" % (entry.name, exc))
                result.failed_paths.append(entry.name)
                if hit is not None:
                    session = hit[2]
                    session.metadata["stale"] = True
                    result.sessions.append(session)
                continue
            if session is None:
                continue
            cache[path] = (mtime, 0, session)
            result.sessions.append(session)

        if not result.failed_paths:
            for path in [p for p in cache if p not in seen]:
                del cache[path]
        return result

    # ------------------------------------------------------------ 磁盘索引
    def _disk_index(self) -> set[str]:
        """`~/.dsh/sessions/<workspace>/<session-id>/` 的 session-id 集合。

        只 `scandir` 两层，**不 open 任何 .zstd**。目录不存在就是空集合。
        """
        found: set[str] = set()
        try:
            workspaces = [e for e in os.scandir(str(self.sessions_root)) if e.is_dir()]
        except OSError:
            return found
        for workspace in workspaces:
            try:
                for entry in os.scandir(workspace.path):
                    if entry.is_dir():
                        found.add(entry.name)
            except OSError:
                continue
        return found

    # ------------------------------------------------------------ 单文件解析
    def _read_one(self, path: str, session_id: str, mtime_ns: int,
                  disk_ids: set[str]) -> AgentSession | None:
        with open(path, encoding="utf-8", errors="replace") as handle:
            raw = json.load(handle)
        if not isinstance(raw, dict):
            return None
        record = raw.get("record") if isinstance(raw.get("record"), dict) else raw
        identity = record.get("identity") if isinstance(record.get("identity"), dict) else {}
        rows = record.get("rows") if isinstance(record.get("rows"), dict) else {}

        cwd = identity.get("cwd") if isinstance(identity.get("cwd"), str) else ""
        created = _int(identity.get("createdAt")) or 0

        title = _get(rows, "title", "val")
        title = title.strip() if isinstance(title, str) and title.strip() else _NO_TITLE

        model = _get(rows, "modelSelection", "val", "lastUsed", "model")
        model = model if isinstance(model, str) else ""

        turns = _int(_get(rows, "sessionStats", "val", "turns"))
        usage = self._usage_of(rows)
        status = self._status_of(rows)

        updated = _int(_get(rows, "timeContext", "val", "lastMessageTime")) or 0
        if not updated:
            updated = _int(_get(rows, "sessionListMetadata", "val", "lastPromptAt")) or 0
        if not updated:
            updated = created
        if not updated:
            updated = int(mtime_ns / 1_000_000)

        work_dir = _get(rows, "workingDirectory", "val")
        if not (isinstance(work_dir, str) and work_dir):
            work_dir = cwd

        return AgentSession(
            id="dsh:" + session_id,
            provider_id=self.id,
            title=title,
            project_path=os.path.basename(str(work_dir).rstrip("\\/")) if work_dir else "",
            working_directory=work_dir if isinstance(work_dir, str) else "",
            model=model,
            status=status,
            started_at=created,
            updated_at=updated,
            message_count=None,          # turns 是轮数，不是消息数，不能混填
            usage=usage,
            on_disk=session_id in disk_ids,
            metadata={"raw_id": session_id, "turns": turns, "source_path": path},
        )

    @staticmethod
    def _usage_of(rows: dict) -> AgentUsage | None:
        totals = _get(rows, "tokenUsage", "val", "totals")
        if not isinstance(totals, dict):
            return None
        parts = (
            _int(totals.get("uncachedInputTokens")),
            _int(totals.get("outputTokens")),
            _int(totals.get("cacheReadTokens")),
            _int(totals.get("cacheWriteTokens")),
        )
        if any(p is None for p in parts):
            return None
        return AgentUsage(input_tokens=parts[0], output_tokens=parts[1],
                          cache_read_tokens=parts[2], cache_write_tokens=parts[3],
                          total_tokens=total_of(*parts), source="native")

    @staticmethod
    def _status_of(rows: dict) -> str:
        """DSH 状态判定的唯一实现点。真值表见架构文档 §4.4。

        三个信号：`openTurnStartSeq`（有回合在跑）、`turnOpen`（在等审批）。
        两者都是"打开"语义，冲突时保留 active —— 它们不互斥。
        """
        boundary = _get(rows, "turnBoundary", "val")
        if isinstance(boundary, dict) and "openTurnStartSeq" in boundary:
            raw = boundary.get("openTurnStartSeq")
            if raw is None:
                opened: bool | None = False      # 显式 null = 没有回合在跑
            elif _int(raw) is not None and _int(raw) >= 0:
                opened = True
            else:
                opened = None                    # 类型不对：什么都不能断言
        else:
            opened = None                        # turnBoundary 整体缺失
        approve = _tri(_get(rows, "approvalState", "val", "turnOpen"))

        if opened is True:
            return STATUS_ACTIVE
        if opened is None:
            return STATUS_ACTIVE if approve is True else STATUS_UNKNOWN
        return STATUS_ACTIVE if approve is True else STATUS_IDLE

    # ---- G3.2 行为语义（原 watch.py 的 provider_id 分支，逐字段保真迁入） ----
    def events(self, prev: AgentSession | None, cur: AgentSession) -> list[str]:
        """active → idle 且 updated_at 前进 → turn_done（DSH 不产出 completed，
        active→idle 就是它说完了一轮）。"""
        if prev is None:
            return []
        if cur.updated_at > prev.updated_at and prev.status == STATUS_ACTIVE \
                and cur.status == STATUS_IDLE:
            return ["turn_done"]
        return []

    def is_running(self, s: AgentSession, now_ms: int, window_s: float) -> bool:
        """DSH 用严格的 `active`（openTurnStartSeq / turnOpen 真值表）。"""
        return s.status == STATUS_ACTIVE


class CursorProvider(BaseProvider):
    """读 Cursor 的本地会话记录。**两代存储布局都支持**（2026-12-08 真机对拍）：

    - **新版（2.x，实测）**：会话清单在
      `User/globalStorage/conversation-search.db` 的 `conversations` 表
      （id / title / updated_at / is_archived），正文按会话散在
      `~/.cursor/projects/<工作区>/agent-transcripts/<会话id>/<会话id>.jsonl`
      （JSONL：`role` 行是消息，`{"type":"turn_ended"}` 行是轮次终结标记）。
      旧 `workspaceStorage/*/state.vscdb` 的 `*chatdata*` key 在新版已清空
      （`composer.planMigrationToHomeDirCompleted = true`），只剩布局状态。
    - **旧版**：`workspaceStorage/<hash>/state.vscdb` 的 `ItemTable` 按 key 存
      JSON（`workbench.panel.aichat.view.aichat.chatdata` / `composerData`）。
      版本之间会漂，所以**不做 key 白名单**：全表扫、按片段（`chatdata` /
      `composer`）发现候选，解析不动记 failed_paths——最多丢数据，不会炸。

    SQLite 打开顺序：先 `mode=ro`（能读到 WAL 里的最新写入），失败退
    `mode=ro&immutable=1`（绕开写锁，代价是可能落后一次 checkpoint）。

    状态语义（新版依据正文 JSONL 的真信号；旧版仍保守）：
    - 正文最后一行是 `role` 行（轮次没闭合）→ `status=active`；
    - `turn_ended` 计数比上一轮多 → 发 `turn_done`；两个 hook 只在有正文的
      会话上生效，没正文（清单里没轮次信息）就都不发——沉默好过误报；
    - `can_open` False（CLI 不支持按会话唤起）、`token_source="none"`
      （本地库不带 token 计数，绝不估）；
    - 已知局限：清单没有创建时间（`started_at=0`）、没有会话→工作目录映射
      （`working_directory=""`）。
    """

    id = "cursor"
    name = "Cursor"
    label = "Cursor"
    can_open = False
    token_source = "none"

    def __init__(self, root: Path | None = None, global_db: Path | None = None,
                 projects_root: Path | None = None):
        super().__init__(root=root)
        # root 指向旧版的 workspaceStorage；global_db / projects_root 是新版
        # 的清单库与正文根。global_db 默认取 root 旁（`…/User`）的 globalStorage。
        self._global_db: Path = (Path(global_db) if global_db is not None
                                 else self.root.parent / "globalStorage"
                                 / "conversation-search.db")
        self._projects: Path = (Path(projects_root) if projects_root is not None
                                else Path.home() / ".cursor" / "projects")

    def probe(self) -> bool:
        """任一代存储存在即算装了（一次 stat，只能在后台线程调）。"""
        return os.path.isdir(str(self.root)) or self._global_db.is_file()

    def default_root(self) -> Path:
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "Cursor" / "User" / "workspaceStorage"

    def scan(self, cache: dict) -> ScanResult:
        result = ScanResult(provider_id=self.id)
        try:
            installed = self.probe()
        except OSError:
            installed = False
        result.installed = installed
        if not installed:
            return result

        seen: set[str] = set()
        self._scan_legacy(cache, result, seen)
        self._scan_global(cache, result, seen)

        # 与另两家同规：只有「整轮完整枚举且零失败」才允许淘汰缓存项
        if not result.failed_paths:
            for p in [p for p in cache if p not in seen]:
                del cache[p]
        return result

    # ------------------------------------------------------------ 新版布局
    def _scan_global(self, cache: dict, result: ScanResult, seen: set[str]) -> None:
        """conversation-search.db 的会话清单 + 正文 JSONL 的轮次/计数。"""
        if not self._global_db.is_file():
            return                       # 旧版-only 的机器没有清单库：正常情况
        rows, failed = self._read_global()
        if failed:
            result.failed_paths.append(failed)
            return
        for raw_id, title, updated_at, is_archived in rows:
            sid = str(raw_id or "").strip()
            if not sid:
                continue
            title = str(title or "").strip()
            stats = self._transcript_stats(sid, cache, seen)
            msgs, turns, open_turn, tr_path = stats
            if not title and msgs is None:
                continue          # 没标题又没正文：首次启动的占位会话，跳过
            result.sessions.append(AgentSession(
                id=f"cursor:{sid}",
                provider_id=self.id,
                title=title or _NO_TITLE,
                status=STATUS_ACTIVE if open_turn else STATUS_IDLE,
                started_at=0,    # 清单表没有创建时间，诚实置零
                updated_at=_int(updated_at) or 0,
                message_count=msgs,
                metadata={"raw_id": sid, "source": "search-index",
                          "source_path": tr_path, "archived": bool(is_archived),
                          "turns": turns, "open_turn": open_turn},
            ))

    def _read_global(self) -> tuple[list[tuple], str]:
        """读清单表；ro 优先（见 WAL）、immutable 兜底，全败返回失败名。"""
        db = str(self._global_db)
        last: Exception | None = None
        for tail in ("mode=ro", "mode=ro&immutable=1"):
            uri = "file:" + db.replace("\\", "/") + "?" + tail
            try:
                import sqlite3
                conn = sqlite3.connect(uri, uri=True)
                try:
                    rows = conn.execute(
                        "SELECT id, title, updated_at, is_archived "
                        "FROM conversations ORDER BY updated_at DESC").fetchall()
                finally:
                    conn.close()
                return rows, ""
            except Exception as exc:  # noqa: BLE001 — 锁住/损坏：换姿势再试一次
                last = exc
        crash.warn("agent/cursor 清单库读取失败: %r" % (last,))
        return [], os.path.basename(db)

    def _transcript_stats(self, sid: str, cache: dict,
                          seen: set[str]) -> tuple[int | None, int, bool, str]:
        """找 `projects/*/agent-transcripts/<sid>/<sid>.jsonl` 并统计。

        返回 (消息数 | None, turn_ended 计数, 轮次未闭合, 正文路径)；
        没找到正文时消息数是 None（调用方据此跳过占位会话）。
        """
        path = self._find_transcript(sid)
        if path is None:
            return None, 0, False, ""
        seen.add(path)
        try:
            mtime = int(Path(path).stat().st_mtime_ns)
        except OSError:
            return None, 0, False, ""
        hit = cache.get(path)
        if hit is not None and hit[0] == mtime:
            msgs, turns, open_turn = hit[2]
            return msgs, turns, open_turn, path
        msgs, turns, open_turn = self._parse_transcript(path)
        cache[path] = (mtime, 0, (msgs, turns, open_turn))
        return msgs, turns, open_turn, path

    def _find_transcript(self, sid: str) -> str | None:
        """正文按工作区目录散放，逐个找 `agent-transcripts/<sid>/<sid>.jsonl`。"""
        try:
            projects = [e for e in os.scandir(str(self._projects)) if e.is_dir()]
        except OSError:
            return None
        for proj in projects:
            cand = os.path.join(proj.path, "agent-transcripts", sid, sid + ".jsonl")
            if os.path.isfile(cand):
                return cand
        return None

    @staticmethod
    def _parse_transcript(path: str) -> tuple[int, int, bool]:
        """JSONL → (role 行数, turn_ended 行数, 末行是否 role)。

        逐行流式（G7：不整文件 read 进内存）；坏行直接跳过：正文是诊断增强，
        不值得为它牺牲整轮。
        """
        msgs = turns = 0
        open_turn = False
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        node = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(node, dict):
                        continue
                    if node.get("type") == "turn_ended":
                        turns += 1
                        open_turn = False
                    elif isinstance(node.get("role"), str):
                        msgs += 1
                        open_turn = True
        except OSError:
            return 0, 0, False
        return msgs, turns, open_turn

    def events(self, prev: AgentSession | None, cur: AgentSession) -> list[str]:
        """`turn_ended` 计数比上一轮多 = 说完了一轮。没正文时计数都是 0，不发。"""
        if prev is None:
            return []
        before = int((prev.metadata or {}).get("turns") or 0)
        after = int((cur.metadata or {}).get("turns") or 0)
        return ["turn_done"] if after > before else []

    def is_running(self, s: AgentSession, now_ms: int, window_s: float) -> bool:
        """轮次未闭合（正文末行是 role）且清单时间戳还在窗口内，才算在跑。"""
        if not (s.metadata or {}).get("open_turn"):
            return False
        upd = int(s.updated_at or 0)
        if not upd:
            return False
        return now_ms - upd <= window_s * 1000

    # ------------------------------------------------------------ 旧版布局
    def _scan_legacy(self, cache: dict, result: ScanResult, seen: set[str]) -> None:
        """workspaceStorage/*/state.vscdb 的 key 发现式扫描（旧版 Cursor）。"""
        try:
            stores = [e for e in os.scandir(str(self.root)) if e.is_dir()]
        except OSError as exc:
            if os.path.isdir(str(self.root)):
                # 目录存在才算是错误；不存在（纯新版用户）是正常情况
                crash.warn("agent/cursor 枚举失败: %r" % (exc,))
                result.failed_paths.append(os.path.basename(str(self.root)))
            return
        for store in stores:
            db = Path(store.path) / "state.vscdb"
            if not db.is_file():
                continue
            path = str(db)
            seen.add(path)
            try:
                mtime = int(db.stat().st_mtime_ns)
            except OSError as exc:
                crash.warn("agent/cursor stat 失败: %s (%r)" % (db.name, exc))
                result.failed_paths.append(store.name)
                continue
            hit = cache.get(path)
            if hit is not None and hit[0] == mtime:
                result.sessions.extend(hit[2])
                continue
            sessions, failed = self._read_store(store.path, path)
            result.failed_paths.extend(failed)
            cache[path] = (mtime, 0, sessions)
            result.sessions.extend(sessions)

    # ------------------------------------------------------------ 单库解析
    def _read_store(self, store_dir: str, db_path: str) -> tuple[list[AgentSession], list[str]]:
        """一个 state.vscdb → (会话列表, 失败目录名列表)。库坏只记 failed 不抛。"""
        import sqlite3
        cwd = self._workspace_cwd(store_dir)
        uri = "file:" + db_path.replace("\\", "/") + "?mode=ro&immutable=1"
        try:
            conn = sqlite3.connect(uri, uri=True)
            try:
                rows = conn.execute("SELECT key, value FROM ItemTable").fetchall()
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 — 坏库/驱动缺失：整店失败但不炸
            crash.warn("agent/cursor 读取失败: %s (%r)" % (os.path.basename(db_path), exc))
            return [], [os.path.basename(store_dir)]

        hash8 = os.path.basename(store_dir)[:8]
        sessions: list[AgentSession] = []
        for key, value in rows:
            if not isinstance(key, str):
                continue
            low = key.lower()
            if not any(hint in low for hint in ("chatdata", "composer")):
                continue
            node = self._json_of(value)
            if node is None:
                continue
            sessions.extend(self._sessions_from(node, hash8, cwd, db_path))
        return sessions, []

    @staticmethod
    def _json_of(value):
        """ItemTable 的 value 是 JSON 文本；解析不了返回 None（key 发现式的代价）。"""
        if isinstance(value, bytes):
            try:
                value = value.decode("utf-8", "replace")
            except Exception:  # noqa: BLE001
                return None
        if not isinstance(value, str) or not value:
            return None
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None

    def _sessions_from(self, node, hash8: str, cwd: str, source: str) -> list[AgentSession]:
        """已知容器形状（allComposers / composers / chats，或裸数组）→ 会话。

        合成 id 带桶名（`hash8:chats:0`），避免两个桶都没自带 id 时互相撞号。
        """
        out: list[AgentSession] = []
        if isinstance(node, dict):
            buckets = [(k, node[k]) for k in ("allComposers", "composers", "chats")
                       if isinstance(node.get(k), list)]
        elif isinstance(node, list):
            buckets = [("items", node)]
        else:
            return out
        for name, bucket in buckets:
            for i, item in enumerate(bucket):
                s = self._one(item, hash8, cwd, source, f"{name}:{i}")
                if s is not None:
                    out.append(s)
        return out

    def _one(self, item, hash8: str, cwd: str, source: str,
             synth: str) -> AgentSession | None:
        """一条 Composer / Chat 记录 → AgentSession；字段全宽容，缺标题又缺消息就放弃。"""
        if not isinstance(item, dict):
            return None
        title = item.get("name") or item.get("chatTitle") or item.get("title")
        msgs = item.get("conversation") or item.get("messages") or item.get("bubbleArray")
        created = _int(item.get("createdAt")) or _int(item.get("created")) or 0
        updated = _int(item.get("lastUpdatedAt")) or _int(item.get("updatedAt")) or created
        raw_id = str(item.get("composerId") or item.get("id") or f"{hash8}:{synth}")
        if not title and not isinstance(msgs, list):
            return None
        return AgentSession(
            id=f"cursor:{raw_id}",
            provider_id=self.id,
            title=(str(title).strip() if title else "") or _NO_TITLE,
            project_path=_basename(cwd) if cwd else "",
            working_directory=cwd,
            model="",
            status=STATUS_IDLE,          # 保守：没有在跑信号，都算历史会话
            started_at=_to_ms(created),
            updated_at=_to_ms(updated),
            message_count=len(msgs) if isinstance(msgs, list) else None,
            usage=None,
            on_disk=True,
            metadata={"raw_id": raw_id, "source_path": source},
        )

    @staticmethod
    def _workspace_cwd(store_dir: str) -> str:
        """`workspace.json` 的 folder URI（`file:///d%3A/...`）→ 本地路径；取不到就空。"""
        from urllib.parse import unquote, urlparse
        try:
            with open(os.path.join(store_dir, "workspace.json"), encoding="utf-8",
                      errors="replace") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            return ""
        folder = raw.get("folder") if isinstance(raw, dict) else None
        if not isinstance(folder, str) or not folder.startswith("file:"):
            return ""
        path = unquote(urlparse(folder).path or "")
        if len(path) > 2 and path[0] == "/" and path[2] == ":":
            path = path[1:]              # file:///d:/work → /d:/work → d:/work
        return path


def _to_ms(stamp: int) -> int:
    """Cursor 时间戳以毫秒为主；秒级兜底（10^12 以下视为秒），0/负数原样。"""
    if 0 < stamp < 10 ** 12:
        return stamp * 1000
    return stamp


PROVIDERS: tuple[BaseProvider, ...] = (ClaudeProvider(), DshProvider(), CursorProvider())


def provider_manifest(provider_id: str) -> dict | None:
    """id → manifest（`service.provider_meta()` 转发给页面；页面不 import 本模块）。"""
    for p in PROVIDERS:
        if p.id == provider_id:
            return p.manifest()
    return None


# ---------------------------------------------------------------- 内部


def _stem(path: str) -> str:
    """文件名去掉扩展名（`.jsonl` 与 `.json` 各按自身长度剥）。"""
    name = os.path.basename(str(path or ""))
    for suffix in (".jsonl", ".json"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _parent_dir_name(path: str) -> str:
    return os.path.basename(os.path.dirname(str(path or "")))


def _cached(cache: dict) -> list[AgentSession]:
    """整体失败时把上次缓存原样交出去，让页面继续显示旧数据。"""
    return [item[2] for item in cache.values()]


def _claude_native_usage(cost_row: dict | None) -> AgentUsage | None:
    """`cost-state.modelUsage` 是官方聚合值。任何一个模型缺字段就整体放弃。"""
    if not isinstance(cost_row, dict):
        return None
    models = cost_row.get("modelUsage")
    if not isinstance(models, dict) or not models:
        return None
    sums = [0, 0, 0, 0]
    for item in models.values():
        if not isinstance(item, dict):
            return None
        parts = (
            _int(item.get("inputTokens")),
            _int(item.get("outputTokens")),
            _int(item.get("cacheReadInputTokens")),
            _int(item.get("cacheCreationInputTokens")),
        )
        if any(p is None for p in parts):
            return None      # 部分完整不算完整，整条走兜底
        for i, value in enumerate(parts):
            sums[i] += value
    return AgentUsage(input_tokens=sums[0], output_tokens=sums[1],
                      cache_read_tokens=sums[2], cache_write_tokens=sums[3],
                      total_tokens=total_of(*sums), source="native")


def _claude_estimated_usage(seen: dict[str, dict]) -> AgentUsage | None:
    """兜底：累加去重后的 `assistant.message.usage`（按 `message.id` 的去重已在
    `_read_one` 的流式单遍里做完——同 id 多行是流式分片，不去重会把量虚增一倍
    以上；同 id 的 usage 不一致会在那时记 crash.note）。这是估算值，`source`
    只能是 `estimated` —— **绝不与主源相加**。
    """
    if not seen:
        return None

    sums: list[int | None] = [0, 0, 0, 0]
    keys = ("input_tokens", "output_tokens", "cache_read_input_tokens",
            "cache_creation_input_tokens")
    for usage in seen.values():
        for i, key in enumerate(keys):
            if sums[i] is None:
                continue
            value = _int(usage.get(key))
            if value is None:
                sums[i] = None
                continue
            sums[i] += value
    return AgentUsage(input_tokens=sums[0], output_tokens=sums[1],
                      cache_read_tokens=sums[2], cache_write_tokens=sums[3],
                      total_tokens=total_of(*sums), source="estimated")
