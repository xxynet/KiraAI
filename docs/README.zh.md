<div align="center">

# ✨ KiraAI

点亮数字生命灵魂

[English](/README.md) | 简体中文

[🧭 文档](https://docs.kira-ai.top/zh/)

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/) [![Releases](https://img.shields.io/github/v/release/KiraAI-Dev/KiraAI)](https://github.com/KiraAI-Dev/KiraAI/releases) [![Commit](https://img.shields.io/github/last-commit/KiraAI-Dev/KiraAI?color=green)](https://github.com/KiraAI-Dev/KiraAI/commits) [![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/KiraAI-Dev/KiraAI) [![QQ群](https://custom-icon-badges.demolab.com/badge/QQ群-874381335-00BFFF?style=flat&logo=tencent-qq)](https://qm.qq.com/q/eZBJu9wfFC) [![Discord](https://custom-icon-badges.demolab.com/badge/Discord-KiraAI-00BFFF?style=flat&logo=icons8-discord-48)](https://discord.gg/mRNmVmFHn3)

</div>

KiraAI是一个模块化、多平台的 AI 数字生命项目，它连接多种 AI 服务（LLM、语音识别与合成、图片/视频生成等）与聊天平台（QQ、Telegram、微信、Discord、Bilibili等）。

## 🚀 功能特性

- **角色与记忆**：自定义角色人设，通过记忆插件保存和检索过往互动。
- **可视化管理**：通过 WebUI 管理人设、模型、平台接入、插件和会话，查看运行日志与统计信息。
- **丰富的聊天表达**：支持文本、图片、语音、表情包、文件等消息形式，由 AI 自主组织消息。
- **多平台接入**：连接 QQ、Telegram、微信、Discord、Bilibili 等平台。
- **灵活的 AI 服务配置**：自由配置模型与服务提供商，接入对话、语音识别与合成、图片及视频生成等能力。
- **工具与技能扩展**：通过插件、MCP 和 Skills 接入工具、外部服务与技能，拓展角色的行动能力。
- **子代理协作**：由主代理按需委派任务，让具备不同人设、工具与技能的子代理分工协作，处理复杂任务。
- **WebChat 子代理会话**：直接与子代理聊天，发送图片和文件，在主会话旁查看流式回复与工具调用。

在 WebUI 中打开 **WebChat**，填写标题并选择已启用的子代理预设，即可创建子代理会话。通过会话列表切换主会话与各个子代理会话。子代理会话支持继续发送消息、上传图片和文件（每条消息最多 10 个附件、合计 20 MB）、展开查看工具参数与结果、停止当前执行以及删除会话。删除会话后，不再被其他会话引用的归档附件会被清理；复制到共享工作区的文件会保留。

## 📷 截图

![alt text](/screenshots/webui-light-cn.png)

![alt text](/screenshots/webui-dark-cn.png)

<details>
<summary>📸 聊天截图</summary>

![alt text](/screenshots/image01.jpg)

![alt text](/screenshots/image02.png)

![alt text](/screenshots/image03.png)

![alt text](/screenshots/image04.png)

![alt text](/screenshots/image05.png)

![alt text](/screenshots/image06.png)

</details>

> [!IMPORTANT]
> 本项目在活跃开发期间，可能会有 **破坏性更新**

## 💻 快速开始

> [!NOTE]
> 如需使用其他部署方案，请参考 [部署文档](https://docs.kira-ai.top/zh/deployment/windows.html)

首先，确保你的电脑中安装了 Python 3.10+ 并且添加到了 `PATH` 环境变量。也可以安装 [uv](https://docs.astral.sh/uv/)；它可在需要时自动提供推荐的 Python 3.11 运行时。

前往 [Releases](https://github.com/KiraAI-Dev/KiraAI/releases) 下载标记为 `latest` 的 Release 中的 `Source code
(zip)`
解压并执行 `scripts/run.bat` （Windows 用户） 或执行 `scripts/run.sh` （Linux、Mac 用户）

## 🧪 开发指南

<details>
<summary>展开开发指南</summary>

## 📦 环境要求
- Python 3.10+ （推荐 3.10-3.12）
- Node.js 22.22.2+ 或 24.15+ 与 npm（用于构建 WebUI 管理面板）
- Windows、macOS 或 Linux

## 🛠️ 安装与初始化
1. 克隆本仓库。
2. 进入 KiraAI 文件夹

## 🎨 构建 WebUI
管理面板是基于 Vue 3 + Vite 的单页应用，首次运行前需要构建一次：

```bash
cd webui/frontend
npm install
npm run build
```

Vite 构建产物会输出到 `webui/static/dist/`。启动时，后端会自动检测 `data/dist/` 下的前端产物——若缺失或版本不匹配，将从 GitHub Releases 自动下载预构建包。若产物不可用，后端访问 `/` 会返回 HTTP 503。

如需前端热重载开发，在同目录下运行 `npm run dev`（Vite 开发服务器监听 `:3000`，会把 `/api` 和 `/sticker` 代理到本地 `:5267` 的 Python 后端）。

本地开发时，可使用 `--webui-dir` 参数指向本地构建产物并跳过版本校验：

```bash
python main.py --webui-dir webui/static/dist --ignore-webui-version-check
```

拉取前端改动后记得重新执行 `npm run build`。

## ▶️ 运行
可通过以下方式启动 KiraAI（venv）：
- Windows 批处理：`scripts\run.bat`
- Linux 脚本：`scripts/run.sh`（先赋予可执行权限）

安装了 `uv` 时，启动脚本会自动使用它。若需要手动创建相同环境：

```bash
uv venv venv --python 3.11 --seed
```

随后安装依赖并启动 KiraAI：

```powershell
# Windows
uv pip install --python .\venv\Scripts\python.exe -r requirements.txt
.\venv\Scripts\python.exe main.py
```

```bash
# macOS / Linux
uv pip install --python venv/bin/python -r requirements.txt
venv/bin/python main.py
```

`--seed` 会在 `venv` 中保留 `pip`，以便插件在运行时安装其自身依赖。

Linux 赋权并运行：
```bash
chmod +x scripts/run.sh
scripts/run.sh
```

</details>

## ⚙️ 配置项
运行项目后进入WebUI配置
- 提供商
- 适配器
- 人设
...

## 🗂️ 项目结构

<details>
<summary>展开项目结构</summary>

```
KiraAI/
  core/               # 核心模块
    adapter/           # 适配器（聊天平台接入）
    agent/             # 代理执行器、MCP 管理、技能管理
    chat/              # 会话管理与消息处理
    config/            # 配置加载与字段定义
    db/                # 数据库管理与模型
    persona/           # 人设管理
    plugin/            # 插件系统
    prompts/           # 提示词模板
    provider/          # LLM 提供商管理
    statistics/        # 统计模块
    tag/               # 标签系统
    telemetry/         # 遥测模块
    utils/             # 通用工具
    workflow/          # 工作流系统
  data/               # 记忆、表情包、配置文件、插件数据
  docs/               # 项目文档
  scripts/            # 启动脚本
  screenshots/        # 截图
  webui/              # WebUI 前后端
  main.py             # 主启动入口
```

</details>

## 💖 Contributors

<a href="https://github.com/KiraAI-Dev/KiraAI/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=KiraAI-Dev/KiraAI" />
</a>

## ✨ Star History
[![RepoStars](https://repostars.dev/api/embed?repo=KiraAI-Dev%2FKiraAI&theme=dark)](https://repostars.dev/?repos=KiraAI-Dev%2FKiraAI&theme=dark)
