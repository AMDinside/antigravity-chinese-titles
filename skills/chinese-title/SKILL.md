---
name: chinese-title
description: >-
  将 Antigravity 会话列表中的英文或缺失标题检查、翻译并批量更新为简洁准确的中文标题。
  当用户要求“把会话标题改成中文”“翻译历史会话标题”“检查哪些会话标题不是中文”或使用 `/chinese-title` 时激活。
---

# 中文会话标题 (`chinese-title`)

使用插件自带脚本 `scripts/cn_title.py`（通过 `py -3 -X utf8` 运行，确保 Windows 下 UTF-8 零乱码）读取与更新 `ConversationService` 标题。

脚本路径：

- Windows: `%USERPROFILE%\.gemini\config\plugins\chinese-titles\scripts\cn_title.py`

## 操作流程

### 1. 检查需要中文化的会话

运行：

```powershell
py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" list --missing-only --json
```

如果用户还想包含已归档会话，加上 `--include-archived`。

### 2. 为每条待处理会话拟定高质量中文标题

标题规范：

- 简洁准确，建议 **4–16 个汉字**，直接概括用户意图或核心主题。
- 保留必要的技术/产品专有名词（如 `V2RayN`、`Acrobat`、`RustDesk`、`Docker`、`Steam`、`SSH`、`Antigravity` 等），不要生硬音译或直译品牌名。
- 避免“帮我…”“请问…”“关于…”等口语前缀。
- 如果某条会话 `title` 已经包含中文字符，**不要改动**（除非用户明确要求重写该标题）。

### 3. 写入更新

- **单条更新（例如只改当前会话）**：

```powershell
py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" set --id "<conversation-id>" --title "<中文标题>"
```

- **批量更新（多条历史会话）**：通过 UTF-8 JSON 传给 `batch-apply`（先用临时 JSON 文件或管道传 stdin）：

```powershell
@'
{
  "<id-1>": "<中文标题 1>",
  "<id-2>": "<中文标题 2>"
}
'@ | py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" batch-apply
```

可以先加 `--dry-run` 预览。若用户希望不消耗大模型直接用摘要粗略截取，也可用 `auto-fix --all --dry-run` 预览后再决定。

### 4. 向用户汇报结果

用简洁的表格列出 **会话短 ID、原标题、新中文标题、状态**；如果有跳过或失败项，明确说明原因。
