# Antigravity 中文会话标题插件 (`antigravity-chinese-titles`)

自动将 Google Antigravity 会话列表中的英文或缺失标题改为简洁、准确的中文标题，并提供历史会话一键批量中文化技能。

## 解决什么问题

Antigravity 自动生成的会话标题写入在 `annotations.title` 中，有时会以英文输出（例如 `Translate Chat Titles To Chinese`、`Gemini Network Connection Troubleshooting`）。本插件通过轻量的生命周期 Hook 与技能，让新旧会话都能稳定保持简洁自然的中文标题。

## 工作原理

1. **双模式自适应 `PreInvocation` Hook**（仅在每轮对话首次模型调用前 `invocationNum == 0` 触发）
   - **当 Hook 子进程未注入 `ANTIGRAVITY_LS_ADDRESS` / `ANTIGRAVITY_CSRF_TOKEN` 时（Antigravity 桌面版默认行为）**：
     - 读取本地会话 `artifactDirectoryPath/scratch/.chinese_titles_state.json`。
     - 若该会话已标记完成（`done: true`），**0ms、0 Token 彻底静默**。
     - 否则（新建会话），注入一条极简提示（每会话最多 2 次），让模型在完成本轮任务时顺手运行 `cn_title.py ensure --id <id> --title "<4-16字中文标题>"`；`ensure` 在工具 Shell（具备 LS 环境变量）中检测当前标题，**已含中文则自动跳过**，为空或英文则写入中文标题，并标记 `done: true`，此后永久静默。
   - **当 Hook 子进程具备 LS 环境变量时**：直接通过 `ConversationService` 精确检查与兜底，已有中文直接静默跳过。
2. **历史会话批量中文化（`chinese-title` Skill）**
   - 对话中直接说「把所有历史英文会话标题批量改成中文」或使用 `/chinese-title`，即可扫描所有历史英文会话，由模型统一拟定高质量中文标题并批量写入（自动标记 `done: true`）。

## 环境要求

- Google Antigravity（支持插件、Hooks 与 `ConversationService`）
- Python 3（无任何第三方依赖，仅使用标准库）
  - Windows 默认使用 `py -3 -X utf8`（避免 GBK 乱码与 Microsoft Store `python3` 占位符）
  - macOS / Linux 可将 `hooks.json` 中的 `py -3 -X utf8` 替换为 `python3 -X utf8`

## 安装

将本仓库克隆（或解压）到 Antigravity 全局插件目录 `~/.gemini/config/plugins/chinese-titles`：

### Windows (PowerShell)

```powershell
git clone https://github.com/AMDinside/antigravity-chinese-titles.git "$env:USERPROFILE\.gemini\config\plugins\chinese-titles"
```

### macOS / Linux

```bash
git clone https://github.com/AMDinside/antigravity-chinese-titles.git ~/.gemini/config/plugins/chinese-titles
# 将 hooks.json 中的 "py -3 -X utf8" 替换为 "python3 -X utf8"
sed -i.bak 's/py -3 -X utf8/python3 -X utf8/g' ~/.gemini/config/plugins/chinese-titles/hooks.json && rm ~/.gemini/config/plugins/chinese-titles/hooks.json.bak
```

安装完成后插件默认自动启用。如你已有不少历史中文会话，可运行一次 `sync-state` 让后续打开它们时完全静默：

```powershell
py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" sync-state --include-archived
```

## 命令行用法

```powershell
# 查看连接状态与会话中文标题覆盖统计
py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" status

# 列出所有非中文/空标题会话（可加 --include-archived / --json）
py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" list --missing-only

# 仅在当前标题为空或无中文时更新，并标记为已完成
py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" ensure --id "<会话ID>" --title "<中文标题>"

# 强制修改某条会话标题
py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" set --id "<会话ID>" --title "<中文标题>"

# 批量本地提取兜底预览（不消耗大模型 Token）
py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" auto-fix --all --dry-run

# 通过 UTF-8 JSON 映射批量写入标题
'{"<id-1>": "<中文标题1>", "<id-2>": "<中文标题2>"}' | py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" batch-apply

# 将已有中文标题的会话标记为已完成（Hook 永久静默）
py -3 -X utf8 "$env:USERPROFILE\.gemini\config\plugins\chinese-titles\scripts\cn_title.py" sync-state --include-archived
```

## 目录结构

```text
chinese-titles/
├── plugin.json                      # 插件清单
├── hooks.json                       # PreInvocation Hook 配置
├── assets/
│   └── logo.svg                     # 插件图标
├── scripts/
│   └── cn_title.py                  # Hook 入口与 CLI 工具（纯标准库）
├── skills/
│   └── chinese-title/
│       └── SKILL.md                 # 历史会话批量中文化技能
├── LICENSE                          # MIT 许可证
└── README.md
```

## License

[MIT](./LICENSE) © AMDinside
