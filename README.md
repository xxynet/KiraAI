<div align="center">

# ✨ KiraAI

Light up the digital soul

English | [简体中文](docs/README.zh.md)

[🧭 Documentation](https://docs.kira-ai.top)

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/) [![Releases](https://img.shields.io/github/v/release/KiraAI-Dev/KiraAI)](https://github.com/KiraAI-Dev/KiraAI/releases) [![Commit](https://img.shields.io/github/last-commit/KiraAI-Dev/KiraAI?color=green)](https://github.com/KiraAI-Dev/KiraAI/commits) [![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/KiraAI-Dev/KiraAI) [![QQ群](https://custom-icon-badges.demolab.com/badge/QQ群-874381335-00BFFF?style=flat&logo=tencent-qq)](https://qm.qq.com/q/eZBJu9wfFC) [![Discord](https://custom-icon-badges.demolab.com/badge/Discord-KiraAI-00BFFF?style=flat&logo=icons8-discord-48)](https://discord.gg/mRNmVmFHn3)

</div>

KiraAI is a modular, multi-platform project for bringing AI characters to life. It connects various AI services (LLM, TTS, STT, image/video generation, etc.) and chat platforms (QQ, Telegram, WeChat, Discord, Bilibili, etc.).

## 🚀 Features

- **Characters and memory**: Customize character personas and use the memory plugin to save and retrieve past interactions.
- **Visual management**: Manage personas, models, platform connections, plugins, and sessions through the WebUI, with access to runtime logs and statistics.
- **Rich chat expression**: Support text, images, voice messages, stickers, and more, with AI deciding how to compose messages.
- **Multi-platform connectivity**: Connect to QQ, Telegram, WeChat, Discord, Bilibili, and more.
- **Flexible AI service configuration**: Configure models and service providers for conversation, speech recognition and synthesis, image and video generation, and more.
- **Tools and skills**: Connect tools, external services, and skills through plugins, MCP, and Skills to expand what characters can do.
- **Subagent collaboration**: The main agent delegates tasks as needed to subagents with different personas, tools, and skills, coordinating their work to handle complex tasks.
- **WebChat agent conversations**: Chat directly with subagents, send images and files, and follow streamed replies and tool calls alongside the main conversation.

In the WebUI, open **WebChat** and create an agent conversation by entering a title and choosing an enabled subagent preset. Switch between the main chat and agent conversations in the conversation list. Each agent conversation supports follow-up messages, image and file attachments (up to 10 files and 20 MB total per message), expandable tool arguments and results, stopping a running turn, and deleting the conversation. Deletion removes archived attachments once no other conversation references them; files copied into the shared workspace remain available.

## 📷 ScreenShots

![alt text](screenshots/webui-light-en.png)

![alt text](screenshots/webui-dark-en.png)

<details>
<summary>📸 CHat screenshots</summary>

![alt text](screenshots/image01.jpg)

![alt text](screenshots/image02.png)

![alt text](screenshots/image03.png)

![alt text](screenshots/image04.png)

![alt text](screenshots/image05.png)

![alt text](screenshots/image06.png)

</details>

> [!IMPORTANT]
> This project is in active development, and **breaking changes** may occur.

## 💻 Quick Start

> [!NOTE]
> For other deployment options, see the [Deployment Guide](https://docs.kira-ai.top/deployment/windows.html).

First of all, install Python 3.10+ and add it to the `PATH` environment variable. Alternatively, install [uv](https://docs.astral.sh/uv/); it can provide the preferred Python 3.11 runtime automatically.

Go to [Releases](https://github.com/KiraAI-Dev/KiraAI/releases) and download `Source code
(zip)` from the release tagged latest

Extract zip and run `scripts/run.bat` on Windows or run `scripts/run.sh` on Linux or Mac

## 🧪 Development Guide

<details>
<summary>Toggle Development Guide</summary>

## 📦 Requirements
- Python 3.10+
- Node.js 22.22.2+ or 24.15+ and npm (required to build the WebUI admin panel)
- Windows, macOS, or Linux

## 🛠️ Setup
1. Clone this repository.
2. Enter KiraAI folder

## 🎨 Build the WebUI
The admin panel is a Vue 3 + Vite single-page app. Build it once before first run:

```bash
cd webui/frontend
npm install
npm run build
```

The Vite build emits to `webui/static/dist/`. At startup, the backend checks for the matching frontend dist in `data/dist/` — if missing or outdated, it automatically downloads the pre-built bundle from GitHub Releases. The backend returns HTTP 503 at `/` if no dist is available.

For frontend development with hot-reload, run `npm run dev` in the same directory (Vite dev server on `:3000`, proxies `/api` and `/sticker` to the Python backend on `:5267`).

To use your local build instead of the downloaded one, pass `--webui-dir` and optionally skip the version check:

```bash
python main.py --webui-dir webui/static/dist --ignore-webui-version-check
```

Re-run `npm run build` after pulling frontend changes.

## ▶️ Run
You can start KiraAI via (venv):
- Batch script: `scripts\run.bat`
- Linux script: `scripts/run.sh` (make executable first)

When `uv` is installed, the scripts automatically use it. To create the same environment manually:

```bash
uv venv venv --python 3.11 --seed
```

Then install dependencies and start KiraAI:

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

`--seed` keeps `pip` in `venv`, which lets plugins install their own dependencies at runtime.

Make Linux script executable and run:
```bash
chmod +x scripts/run.sh
scripts/run.sh
```

</details>

## ⚙️ Configuration
Run the project & enter webui to configure:
- Providers
- Adapters
- Persona
...

## 🗂️ Project Structure

<details>
<summary>Toggle Project Structure</summary>

```
KiraAI/
  core/               # Core modules
    adapter/           # Chat platform adapters
    agent/             # Agent executor, MCP & skill management
    chat/              # Session management & message handling
    config/            # Configuration loading & field definitions
    db/                # Database management & models
    persona/           # Persona management
    plugin/            # Plugin system
    prompts/           # Prompt templates
    provider/          # LLM provider management
    statistics/        # Statistics module
    tag/               # Tag system
    telemetry/         # Telemetry module
    utils/             # Common utilities
    workflow/          # Workflow system
  data/               # Memory, stickers, configs, plugin data
  docs/               # Documentation
  scripts/            # Launch scripts
  screenshots/        # Screenshots
  webui/              # WebUI backend & frontend
  main.py             # Main launcher
```

</details>

## 💖 Contributors

<a href="https://github.com/KiraAI-Dev/KiraAI/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=KiraAI-Dev/KiraAI" />
</a>

## ✨ Star History
[![RepoStars](https://repostars.dev/api/embed?repo=KiraAI-Dev%2FKiraAI&theme=dark)](https://repostars.dev/?repos=KiraAI-Dev%2FKiraAI&theme=dark)
