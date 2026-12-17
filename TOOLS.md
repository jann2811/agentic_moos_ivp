# CLIs and MCP servers

*Written by Claude Code (Claude Opus 5.5) from the installed versions on Jann Heritier's laptop, 2026-12-12.*

Every program and MCP server our agent setup uses or can reach, with its version. What the agent may do with
them is in [PERMISSIONS.md](PERMISSIONS.md).

Machine: Ubuntu 24.04.5 LTS under WSL2. Maximilian von Neukirch's versions: Ubuntu 26.04.1 LTS (native).

## Coding agent

| Tool | Version | Notes |
|---|---|---|
| Claude Code, VS Code extension | 2.1.345 | Used for all of Jann's logged sessions (2.1.337 until 2026-12-10). Brings its own CLI in the same version. Model: Claude Opus 5.5 (`claude-opus-5-5`), in auto mode. |
| Claude Code, terminal CLI | v2.1.351 | Used for all of Maximilian's logged sessions. Model: Claude Opus 5.5 (`claude-opus-5-5`), in plan mode. |
| VS Code | 1.150.0 | Host for the extension (Jann). |
| Zed | 1.31.0 | Used for all manual work that has not be done in claude code (Maximilian). |

## MCP servers

The repo needs none of them and has no `.mcp.json`, so a clean clone starts without any project MCP server. The servers below are present in both of our setups, except VSCode specific ones (Jann) and graft (Maximilian). They may not be used during the project, but since they are pinstalled and may be used during the course of this project, we include them here.

| Server | Version | Where it comes from | What it can reach |
|---|---|---|---|
| `gemini` (`@rlabs-inc/gemini-mcp`) | 0.8.1 | User config, started with `npx -y @rlabs-inc/gemini-mcp`. Runs on Node.js 18.19.1 / npm 9.2.0. The version isn't pinned in the config. | Sends prompts, code and files to Google's Gemini API. Needs an API key, which stays in the user config. |
| `claude.ai Claude Docs` | hosted, no version shown | Connector of the claude.ai account (`https://api.anthropic.com/v1/pages/mcp`) | Reads and writes documents in the claude.ai account. |
| `claude-artifacts` | no separate version shown | Provided by the Claude Code session | Publishes pages to claude.ai, private by default. |
| `claude-vscode` | no separate version shown | Provided by the VS Code session | Reads editor diagnostics, open editors and terminal commands. |
| `easel` | no separate version shown | Claude Code plugin `cc-plugin-easel` | Draws charts in the chat. |
| `graft` | v0.3.1 | https://github.com/AEndrix03/Graft.git | Reduces token usage by doing efficient tree-based project (file) management |

## Command-line tools

| Tool | Version | Used for |
|---|---|---|
| git | 2.43.0 | Version control |
| bash | 5.2.21 | Build and test scripts |
| CMake | 3.28.3 | Build |
| GNU Make | 4.3 | Build |
| GCC | 13.3.0 | Build |
| patch | 2.7.6 | Build (PROJ patch in MOOSGeodesy) |
| Python | 3.12.3 | Screenshot tests, the hook and its tests |
| Pip | 25.1.1 | Package management for Python dependencies |
| Pillow | 13.0.0 | Screenshot capture and comparison, in `.venv` (`tests/visual/requirements.txt` asks for `>=11`) |
| Xvfb | 21.1.12 | Virtual display for the screenshot tests |
| xdotool | 3.20160805.1 | Finds and controls windows in the screenshot tests |
| Mesa (`libgl1-mesa-dri`) | 25.2.8 | Software OpenGL rendering; a different version can change the golden screenshots |
| pdftotext (poppler-utils) | 24.02.0 | Lets the agent read PDFs; not needed for build or tests |

Build libraries (apt): `libfltk1.3-dev` 1.3.8, `freeglut3-dev` 3.4.0, `libtiff-dev` 4.5.1, `libpng-dev` 1.6.43,
`libjpeg-dev` 8c, `libxinerama-dev` 1.1.4, `libxft-dev` 2.3.6.

The MOOS programs the tests and missions call (`pAntler`, `uPokeDB`, `aloggrep`, `utest`, …) are built from this repo into
`bin/`, so their version is the commit.
