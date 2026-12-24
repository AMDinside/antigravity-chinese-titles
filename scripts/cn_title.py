#!/usr/bin/env python3
"""Antigravity 中文会话标题插件脚本.

支持两种运行方式:
1. 生命周期 Hook 模式 (PreInvocation / Stop): `py -3 -X utf8 cn_title.py hook`
   - 若 Hook 子进程具备 ANTIGRAVITY_LS_ADDRESS / ANTIGRAVITY_CSRF_TOKEN，
     则直接调用 ConversationService 检查或兜底。
   - 若 Hook 子进程未注入上述环境变量（Antigravity 桌面版默认行为），
     则基于本地 scratch 状态文件，每会话仅提醒 1 次（最多 2 次）让模型通过
     `ensure` 命令顺手完成中文标题校验与写入；一旦确认中文即永久静默（0 Token）。
2. 命令行管理模式: `status` / `list` / `ensure` / `set` / `batch-apply` / `auto-fix` / `sync-state`
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.request
from typing import Any

# 确保 Windows 下 stdin/stdout/stderr 均使用 UTF-8
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
CODE_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
URL_RE = re.compile(r"https?://\S+")
WIN_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[^\\\s\"'<>|]+\\)*([^\\\s\"'<>|]+)")
MULTI_SPACE_RE = re.compile(r"\s+")
TRAILING_PUNCT_RE = re.compile(r"[\s，。！？、；：,.!?;:~—…\-_/\\|`'\"“”‘’()（）\[\]【】]+$")
LEADING_PUNCT_RE = re.compile(r"^[\s#>*\-•·\d.、，。！？：:,.!?/`'\"“”‘’]+")

GREETING_AND_FILLER_PREFIXES = (
    "你好，", "你好,", "你好！", "你好!", "你好 ", "您好，", "您好,", "您好 ",
    "嗨，", "嗨,", "嗨 ", "哈喽，", "哈喽 ",
    "请问一下，", "请问一下", "请问，", "请问", "想问一下", "我想问一下", "我想问",
    "我想请教一下", "我想请教", "我想让你", "我希望你", "我想要你", "我想",
    "请你帮我", "请帮我", "帮我", "帮忙", "麻烦你帮我", "麻烦帮我", "麻烦你", "麻烦",
    "你可以帮我", "可以帮我", "能不能帮我", "能否帮我", "能不能", "能否", "可不可以",
    "请", "我现在", "目前我", "就是",
)

API_TIMEOUT_HOOK = 2.5
API_TIMEOUT_CLI = 10.0
MAX_HOOK_REMINDERS = 2
STATE_FILENAME = ".chinese_titles_state.json"


def _has_ls_env() -> bool:
    return bool(
        os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        and os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    )


def _debug_log(msg: str) -> None:
    if os.environ.get("CN_TITLE_DEBUG") != "1":
        return
    try:
        log_path = Path(tempfile.gettempdir()) / "antigravity-chinese-titles-hook.log"
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{_now_iso()} {msg}\n")
    except Exception:
        pass


def has_chinese(text: str) -> bool:
    """判断文本中是否包含中文字符."""
    return bool(text and CJK_RE.search(text))


def needs_chinese_title(title: str) -> bool:
    """标题为空或不含任何中文字符时返回 True."""
    return not has_chinese((title or "").strip())


def call_conversation_api(
    method: str,
    payload: dict[str, Any],
    timeout: float = API_TIMEOUT_CLI,
) -> dict[str, Any]:
    """调用 Antigravity ConversationService HTTP+JSON 接口."""
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not addr or not token:
        raise RuntimeError("缺少 ANTIGRAVITY_LS_ADDRESS 或 ANTIGRAVITY_CSRF_TOKEN 环境变量")

    url = f"http://{addr}/product.v1.ConversationService/{method}"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": token,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw) if raw.strip() else {}


def list_all_conversations(
    include_archived: bool = False,
    timeout: float = API_TIMEOUT_CLI,
) -> list[dict[str, Any]]:
    """分页拉取所有会话."""
    conversations: list[dict[str, Any]] = []
    page_token = ""
    while True:
        body: dict[str, Any] = {
            "pageSize": 100,
            "includeArchived": include_archived,
        }
        if page_token:
            body["pageToken"] = page_token
        resp = call_conversation_api("ListConversations", body, timeout=timeout)
        conversations.extend(resp.get("conversations") or [])
        page_token = resp.get("nextPageToken") or ""
        if not page_token:
            break
    return conversations


def clean_title_text(title: str) -> str:
    """规范化标题文本（去换行、多余空白与首尾杂标点）."""
    t = MULTI_SPACE_RE.sub(" ", (title or "").replace("\r", " ").replace("\n", " ")).strip()
    t = t.strip("`'\"“”《》")
    return t


def extract_fallback_chinese_title(text: str, max_len: int = 20) -> str:
    """从用户输入或 summary 中本地提取简洁中文标题（兜底用）."""
    if not text or not has_chinese(text):
        return ""

    cleaned = CODE_BLOCK_RE.sub(" ", text)
    cleaned = URL_RE.sub(" ", cleaned)
    cleaned = WIN_PATH_RE.sub(r"\1", cleaned)
    cleaned = cleaned.replace("`", "")

    first_line = ""
    for line in cleaned.splitlines():
        candidate = LEADING_PUNCT_RE.sub("", line.strip())
        if candidate and has_chinese(candidate):
            first_line = candidate
            break
    if not first_line:
        return ""

    s = MULTI_SPACE_RE.sub(" ", first_line).strip()

    stripped = s
    for _ in range(3):
        changed = False
        for prefix in GREETING_AND_FILLER_PREFIXES:
            if stripped.startswith(prefix):
                rest = stripped[len(prefix):].lstrip(" ，,。.!！:：")
                if rest and has_chinese(rest) and len(rest) >= 2:
                    stripped = rest
                    changed = True
                    break
        if not changed:
            break

    s = stripped or s

    parts = re.split(r"[。！？；!?;]", s)
    if parts and has_chinese(parts[0]):
        s = parts[0].strip()

    if s.startswith("把") and len(s) >= 6 and has_chinese(s[1:]):
        s = s[1:].strip()

    if len(s) > max_len:
        sub_parts = re.split(r"[，,、]", s)
        acc = ""
        for part in sub_parts:
            part = part.strip()
            if not part:
                continue
            next_acc = f"{acc}，{part}" if acc else part
            if len(next_acc) <= max_len:
                acc = next_acc
            else:
                break
        if acc and len(acc) >= 6 and has_chinese(acc):
            s = acc
        else:
            cut = max_len
            if cut < len(s) and s[cut - 1].isascii() and s[cut - 1].isalnum() and s[cut].isascii() and s[cut].isalnum():
                word_end = cut
                while word_end < len(s) and s[word_end].isascii() and s[word_end].isalnum():
                    word_end += 1
                if word_end <= max_len + 6:
                    cut = word_end
                else:
                    word_start = cut
                    while word_start > 0 and s[word_start - 1].isascii() and s[word_start - 1].isalnum():
                        word_start -= 1
                    if word_start >= 6:
                        cut = word_start
            s = s[:cut]

    s = LEADING_PUNCT_RE.sub("", s)
    s = TRAILING_PUNCT_RE.sub("", s)
    s = MULTI_SPACE_RE.sub(" ", s).strip()

    if not has_chinese(s):
        return ""
    return s


def _default_state_path_for_conv(conv_id: str) -> Path:
    """根据会话 ID 推导与 artifactDirectoryPath 一致的 scratch 状态文件路径."""
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    if conv_id:
        for app_dir in ("antigravity", "antigravity-ide", "antigravity-cli"):
            candidate = home / ".gemini" / app_dir / "brain" / conv_id
            if candidate.exists():
                return candidate / "scratch" / STATE_FILENAME
        return home / ".gemini" / "antigravity" / "brain" / conv_id / "scratch" / STATE_FILENAME
    return Path(tempfile.gettempdir()) / "antigravity-chinese-titles" / STATE_FILENAME


def _state_file_path(hook_input: dict[str, Any], conv_id: str = "") -> Path:
    """选择 hook 状态文件路径（绝不写入用户工作区）."""
    art_dir = (hook_input.get("artifactDirectoryPath") or "").strip()
    if art_dir:
        return Path(art_dir) / "scratch" / STATE_FILENAME
    if conv_id:
        return _default_state_path_for_conv(conv_id)
    plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
    if plugin_data:
        return Path(plugin_data) / STATE_FILENAME
    return Path(tempfile.gettempdir()) / "antigravity-chinese-titles" / STATE_FILENAME


def _load_state(path: Path) -> dict[str, Any]:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {"conversations": {}}


def _save_state(path: Path, state: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        convs = state.get("conversations")
        if isinstance(convs, dict) and len(convs) > 200:
            items = sorted(
                convs.items(),
                key=lambda kv: kv[1].get("updated_at", "") if isinstance(kv[1], dict) else "",
                reverse=True,
            )[:200]
            state["conversations"] = dict(items)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass


def _mark_conv_done(conv_id: str, title: str, state_file: str | None = None) -> None:
    """将指定会话标记为已确认中文标题，避免后续 Hook 再注入提示."""
    path = Path(state_file) if state_file else _default_state_path_for_conv(conv_id)
    state = _load_state(path)
    convs_state = state.setdefault("conversations", {})
    entry = convs_state.get(conv_id)
    if not isinstance(entry, dict):
        entry = {}
    entry["done"] = True
    entry["confirmed_title"] = title
    entry["updated_at"] = _now_iso()
    convs_state[conv_id] = entry
    _save_state(path, state)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _emit_json(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.stdout.flush()


def handle_hook() -> int:
    """处理 Antigravity 生命周期 Hook (PreInvocation / Stop)."""
    try:
        raw = sys.stdin.read()
        hook_input = json.loads(raw) if raw.strip() else {}
    except Exception as exc:
        _debug_log(f"stdin_parse_error={exc!r}")
        _emit_json({})
        return 0

    try:
        event = (hook_input.get("hookEventName") or "").strip()
        conv_id = (
            hook_input.get("conversationId")
            or os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
            or ""
        ).strip()
        _debug_log(
            f"enter event={event!r} inv={hook_input.get('invocationNum')} "
            f"conv={conv_id[:8]} has_ls={_has_ls_env()}"
        )
        if not conv_id:
            _emit_json({})
            return 0

        if event == "PreInvocation":
            return _handle_pre_invocation(hook_input, conv_id)
        if event == "Stop":
            return _handle_stop(hook_input, conv_id)
    except Exception as exc:
        _debug_log(f"error exc={exc!r}")

    _emit_json({})
    return 0


def _handle_pre_invocation(hook_input: dict[str, Any], conv_id: str) -> int:
    # 仅在本轮首次模型调用前检查，避免工具调用循环中重复检查和注入
    if int(hook_input.get("invocationNum", 0) or 0) != 0:
        _emit_json({})
        return 0

    state_path = _state_file_path(hook_input, conv_id)
    state = _load_state(state_path)
    convs_state = state.setdefault("conversations", {})
    entry = convs_state.get(conv_id)
    if not isinstance(entry, dict):
        entry = {}

    script_path = Path(__file__).resolve()

    # 模式 1：Hook 子进程具备 LS 环境变量时，直接调用 API 精确判断
    if _has_ls_env():
        conv = call_conversation_api(
            "GetConversation",
            {"conversationId": conv_id},
            timeout=API_TIMEOUT_HOOK,
        )
        current_title = ((conv.get("annotations") or {}).get("title") or "").strip()
        if not needs_chinese_title(current_title):
            if not entry.get("done"):
                entry["done"] = True
                entry["confirmed_title"] = current_title
                entry["updated_at"] = _now_iso()
                convs_state[conv_id] = entry
                _save_state(state_path, state)
            _emit_json({})
            return 0

        reminded_count = int(entry.get("reminded_count", 0) or 0)
        reminded_title = entry.get("reminded_title")
        if reminded_count >= MAX_HOOK_REMINDERS:
            _emit_json({})
            return 0
        if reminded_count >= 1 and reminded_title == current_title:
            _emit_json({})
            return 0

        entry["done"] = False
        entry["reminded_count"] = reminded_count + 1
        entry["reminded_title"] = current_title
        entry["updated_at"] = _now_iso()
        convs_state[conv_id] = entry
        _save_state(state_path, state)

        title_desc = f'"{current_title}"' if current_title else "（空）"
        msg = (
            f"[中文会话标题插件] 当前会话 ({conv_id}) 的标题为 {title_desc}，不包含中文。"
            "请在完成本轮任务时，顺手调用一次以下命令把它改为简洁准确的中文标题"
            "（4-16字，保留 V2RayN/Docker/Acrobat 等专有名词，无需在回复中专门提及）：\n"
            f'`py -3 -X utf8 "{script_path}" ensure --id {conv_id} --title "<中文标题>" --state-file "{state_path}"`'
        )
        _emit_json({
            "injectSteps": [{"systemMessage": {"systemMessage": msg}}],
            "terminationBehavior": "",
        })
        return 0

    # 模式 2：Antigravity 桌面版 Hook 子进程无 LS 环境变量
    # 已确认中文的会话：0ms、0 Token、彻底静默
    if entry.get("done") is True:
        _emit_json({})
        return 0

    reminded_count = int(entry.get("reminded_count", 0) or 0)
    if reminded_count >= MAX_HOOK_REMINDERS:
        _emit_json({})
        return 0

    entry["reminded_count"] = reminded_count + 1
    entry["updated_at"] = _now_iso()
    convs_state[conv_id] = entry
    _save_state(state_path, state)

    msg = (
        f"[中文会话标题插件] 请在本轮任务执行期间或收尾前，顺手调用一次以下命令确保当前会话 ({conv_id}) 的标题为中文"
        "（该命令若检测到标题已含中文会自动跳过并标记完成，不会覆盖已有中文标题；"
        "若为空或英文则会设置为你提供的 4-16 字简洁中文标题，保留 V2RayN/Gemini/Docker/Acrobat 等专有名词；"
        "无需在回复中专门提及此事）：\n"
        f'`py -3 -X utf8 "{script_path}" ensure --id {conv_id} --title "<中文标题>" --state-file "{state_path}"`'
    )
    _emit_json({
        "injectSteps": [{"systemMessage": {"systemMessage": msg}}],
        "terminationBehavior": "",
    })
    return 0


def _handle_stop(hook_input: dict[str, Any], conv_id: str) -> int:
    # 无 LS 环境变量时无法在 Stop hook 调 API，直接快速返回
    if not _has_ls_env():
        _emit_json({})
        return 0

    reason = (hook_input.get("terminationReason") or "").strip()
    if reason in ("ERROR", "USER_CANCELED"):
        _emit_json({})
        return 0

    conv = call_conversation_api(
        "GetConversation",
        {"conversationId": conv_id},
        timeout=API_TIMEOUT_HOOK,
    )
    ann = conv.get("annotations") or {}
    st = conv.get("state") or {}
    current_title = (ann.get("title") or "").strip()

    if not needs_chinese_title(current_title):
        _mark_conv_done(conv_id, current_title, str(_state_file_path(hook_input, conv_id)))
        _emit_json({})
        return 0

    state_path = _state_file_path(hook_input, conv_id)
    state = _load_state(state_path)
    convs_state = state.setdefault("conversations", {})
    entry = convs_state.get(conv_id)
    if not isinstance(entry, dict):
        entry = {}

    if current_title and entry.get("fallback_from") == current_title:
        _emit_json({})
        return 0

    source_text = (hook_input.get("lastUserInput") or "").strip()
    fallback = extract_fallback_chinese_title(source_text)
    if not fallback:
        fallback = extract_fallback_chinese_title((st.get("summary") or "").strip())

    if not fallback:
        _emit_json({})
        return 0

    call_conversation_api(
        "UpdateConversation",
        {
            "conversationId": conv_id,
            "annotations": {"title": fallback},
        },
        timeout=API_TIMEOUT_HOOK,
    )
    entry["fallback_from"] = current_title
    entry["fallback_applied_title"] = fallback
    entry["done"] = True
    entry["confirmed_title"] = fallback
    entry["updated_at"] = _now_iso()
    convs_state[conv_id] = entry
    _save_state(state_path, state)

    _emit_json({})
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    convs = list_all_conversations(include_archived=False)
    missing = [
        c for c in convs
        if needs_chinese_title(((c.get("annotations") or {}).get("title") or ""))
    ]
    current_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    current_title = None
    if current_id:
        for c in convs:
            if c.get("id") == current_id:
                current_title = (c.get("annotations") or {}).get("title") or ""
                break
    report = {
        "ls_address": os.environ.get("ANTIGRAVITY_LS_ADDRESS", ""),
        "current_conversation_id": current_id,
        "current_title": current_title,
        "current_needs_chinese": needs_chinese_title(current_title or "") if current_id else None,
        "total_active_conversations": len(convs),
        "missing_chinese_count": len(missing),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    convs = list_all_conversations(include_archived=args.include_archived)
    items = []
    for c in convs:
        ann = c.get("annotations") or {}
        st = c.get("state") or {}
        title = (ann.get("title") or "").strip()
        summary = (st.get("summary") or "").strip()
        missing = needs_chinese_title(title)
        if args.missing_only and not missing:
            continue
        items.append({
            "id": c.get("id", ""),
            "title": title,
            "summary": summary[:120],
            "needs_chinese": missing,
            "archived": bool(ann.get("archived")),
            "pinned": bool(ann.get("pinned")),
            "updateTime": st.get("updateTime", ""),
        })

    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
    else:
        print(f"共 {len(items)} 条会话" + ("（仅显示非中文/空标题）" if args.missing_only else "") + "：")
        for it in items:
            flag = "[待中文化]" if it["needs_chinese"] else "[已中文]  "
            short_id = it["id"][:8]
            t = it["title"] or "（空标题）"
            s = f" | 摘要: {it['summary'][:40]}" if it["summary"] else ""
            print(f"  {flag} {short_id}  {t}{s}")
    return 0


def cmd_ensure(args: argparse.Namespace) -> int:
    cid = (args.id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
    if not cid:
        print("错误：缺少会话 ID", file=sys.stderr)
        return 1

    conv = call_conversation_api("GetConversation", {"conversationId": cid})
    ann = conv.get("annotations") or {}
    st = conv.get("state") or {}
    current_title = (ann.get("title") or "").strip()

    if not needs_chinese_title(current_title):
        _mark_conv_done(cid, current_title, args.state_file)
        print(json.dumps({
            "ok": True,
            "skipped": True,
            "reason": "already_chinese",
            "id": cid,
            "title": current_title,
        }, ensure_ascii=False))
        return 0

    new_title = clean_title_text(args.title or "")
    if not new_title or not has_chinese(new_title):
        new_title = extract_fallback_chinese_title((st.get("summary") or "").strip())

    if not new_title:
        print(json.dumps({
            "ok": False,
            "skipped": True,
            "reason": "no_chinese_title_available",
            "id": cid,
            "old_title": current_title,
        }, ensure_ascii=False))
        return 0

    call_conversation_api(
        "UpdateConversation",
        {"conversationId": cid, "annotations": {"title": new_title}},
    )
    _mark_conv_done(cid, new_title, args.state_file)
    print(json.dumps({
        "ok": True,
        "skipped": False,
        "id": cid,
        "old_title": current_title,
        "new_title": new_title,
    }, ensure_ascii=False))
    return 0


def cmd_set(args: argparse.Namespace) -> int:
    title = clean_title_text(args.title)
    if not title:
        print("错误：标题不能为空", file=sys.stderr)
        return 1
    cid = args.id.strip()
    resp = call_conversation_api(
        "UpdateConversation",
        {
            "conversationId": cid,
            "annotations": {"title": title},
        },
    )
    updated_title = ((resp.get("annotations") or {}).get("title") or title)
    if has_chinese(updated_title):
        _mark_conv_done(cid, updated_title, args.state_file)
    print(json.dumps({
        "ok": True,
        "id": cid,
        "title": updated_title,
    }, ensure_ascii=False))
    return 0


def cmd_batch_apply(args: argparse.Namespace) -> int:
    if args.file:
        raw = Path(args.file).read_text(encoding="utf-8")
    else:
        raw = sys.stdin.read()
    data = json.loads(raw)

    pairs: list[tuple[str, str]] = []
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(k, str) and isinstance(v, str):
                pairs.append((k.strip(), clean_title_text(v)))
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("id") and item.get("title"):
                pairs.append((str(item["id"]).strip(), clean_title_text(str(item["title"]))))
    else:
        print("错误：JSON 必须是 {id: title} 对象或 [{id, title}] 数组", file=sys.stderr)
        return 1

    results = []
    for cid, new_title in pairs:
        if not cid or not new_title:
            continue
        old_title = ""
        try:
            cur = call_conversation_api("GetConversation", {"conversationId": cid})
            old_title = ((cur.get("annotations") or {}).get("title") or "").strip()
        except Exception as exc:
            results.append({"id": cid, "ok": False, "error": f"读取失败: {exc}"})
            continue

        if args.dry_run:
            results.append({
                "id": cid,
                "ok": True,
                "dry_run": True,
                "old_title": old_title,
                "new_title": new_title,
            })
            continue

        try:
            call_conversation_api(
                "UpdateConversation",
                {"conversationId": cid, "annotations": {"title": new_title}},
            )
            if has_chinese(new_title):
                _mark_conv_done(cid, new_title)
            results.append({
                "id": cid,
                "ok": True,
                "old_title": old_title,
                "new_title": new_title,
            })
        except Exception as exc:
            results.append({
                "id": cid,
                "ok": False,
                "old_title": old_title,
                "new_title": new_title,
                "error": str(exc),
            })

    ok_count = sum(1 for r in results if r.get("ok"))
    print(json.dumps({
        "total": len(results),
        "updated": ok_count,
        "failed": len(results) - ok_count,
        "dry_run": bool(args.dry_run),
        "results": results,
    }, ensure_ascii=False, indent=2))
    return 0 if ok_count == len(results) else 1


def cmd_auto_fix(args: argparse.Namespace) -> int:
    targets: list[dict[str, Any]] = []
    if args.all:
        targets = list_all_conversations(include_archived=args.include_archived)
    else:
        cid = (args.id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or "").strip()
        if not cid:
            print("错误：请指定 --id 或使用 --all", file=sys.stderr)
            return 1
        targets = [call_conversation_api("GetConversation", {"conversationId": cid})]

    results = []
    for c in targets:
        cid = c.get("id", "")
        ann = c.get("annotations") or {}
        st = c.get("state") or {}
        old_title = (ann.get("title") or "").strip()
        if not needs_chinese_title(old_title):
            continue
        fallback = extract_fallback_chinese_title((st.get("summary") or "").strip())
        if not fallback:
            results.append({
                "id": cid,
                "ok": False,
                "skipped": True,
                "old_title": old_title,
                "reason": "摘要中无中文可供本地提取",
            })
            continue
        if not args.dry_run:
            call_conversation_api(
                "UpdateConversation",
                {"conversationId": cid, "annotations": {"title": fallback}},
            )
            _mark_conv_done(cid, fallback)
        results.append({
            "id": cid,
            "ok": True,
            "dry_run": bool(args.dry_run),
            "old_title": old_title,
            "new_title": fallback,
        })

    print(json.dumps({
        "count": len(results),
        "updated": sum(1 for r in results if r.get("ok")),
        "skipped": sum(1 for r in results if r.get("skipped")),
        "dry_run": bool(args.dry_run),
        "results": results,
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_sync_state(args: argparse.Namespace) -> int:
    """将所有已含中文标题的会话标记为已完成，使后续 Hook 零打扰跳过."""
    convs = list_all_conversations(include_archived=args.include_archived)
    synced = 0
    for c in convs:
        cid = c.get("id", "")
        title = ((c.get("annotations") or {}).get("title") or "").strip()
        if cid and not needs_chinese_title(title):
            _mark_conv_done(cid, title)
            synced += 1
    print(json.dumps({
        "ok": True,
        "total": len(convs),
        "synced_done": synced,
    }, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Antigravity 中文会话标题工具")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("hook", help="生命周期 Hook 入口（从 stdin 读取 JSON）")
    sub.add_parser("status", help="检查连接与会话中文标题覆盖情况")

    p_list = sub.add_parser("list", help="列出会话及其标题语言状态")
    p_list.add_argument("--missing-only", action="store_true", help="仅显示为空或不含中文的标题")
    p_list.add_argument("--include-archived", action="store_true", help="包含已归档会话")
    p_list.add_argument("--json", action="store_true", help="输出 JSON 格式")

    p_ensure = sub.add_parser("ensure", help="仅在当前标题为空或无中文时更新为中文标题并标记完成")
    p_ensure.add_argument("--id", help="会话 ID（默认为当前会话）")
    p_ensure.add_argument("--title", default="", help="建议的中文标题")
    p_ensure.add_argument("--state-file", help="状态文件路径（可选）")

    p_set = sub.add_parser("set", help="设置单个会话标题")
    p_set.add_argument("--id", required=True, help="会话 ID")
    p_set.add_argument("--title", required=True, help="新的中文标题")
    p_set.add_argument("--state-file", help="状态文件路径（可选）")

    p_batch = sub.add_parser("batch-apply", help="批量应用 {id: title} JSON 映射")
    p_batch.add_argument("--file", help="JSON 文件路径（省略则从 stdin 读取）")
    p_batch.add_argument("--dry-run", action="store_true", help="仅预览不写入")

    p_auto = sub.add_parser("auto-fix", help="基于摘要本地提取中文标题兜底")
    p_auto.add_argument("--id", help="指定会话 ID（默认为当前会话）")
    p_auto.add_argument("--all", action="store_true", help="处理所有非中文/空标题的会话")
    p_auto.add_argument("--include-archived", action="store_true", help="与 --all 配合包含已归档会话")
    p_auto.add_argument("--dry-run", action="store_true", help="仅预览不写入")

    p_sync = sub.add_parser("sync-state", help="将已有中文标题的会话标记为已完成（Hook 静默跳过）")
    p_sync.add_argument("--include-archived", action="store_true", help="包含已归档会话")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "hook":
        return handle_hook()
    if args.command == "status":
        return cmd_status(args)
    if args.command == "list":
        return cmd_list(args)
    if args.command == "ensure":
        return cmd_ensure(args)
    if args.command == "set":
        return cmd_set(args)
    if args.command == "batch-apply":
        return cmd_batch_apply(args)
    if args.command == "auto-fix":
        return cmd_auto_fix(args)
    if args.command == "sync-state":
        return cmd_sync_state(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
