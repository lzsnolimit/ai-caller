[English](README.md) | 简体中文

# AI Caller

[![CI](https://github.com/lzsnolimit/ai-caller/actions/workflows/ci.yml/badge.svg)](https://github.com/lzsnolimit/ai-caller/actions/workflows/ci.yml)
[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB)
![Node.js 22.13+](https://img.shields.io/badge/Node.js-22.13%2B-339933)
![Platforms: macOS | Linux](https://img.shields.io/badge/Platforms-macOS%20%7C%20Linux-lightgrey)

通过蓝牙免提（HFP）把一部真实手机接到 AI 语音助手。AI 可以替你拨打电话，也可以接听来电。

Mac（内置蓝牙控制器）或 Linux 电脑（例如树莓派，使用 BlueZ + PipeWire）作为手机的蓝牙免提设备。网关把通话音频发给 OpenAI 实时语音模型，再把模型的声音送回通话。网页控制台管理手机、通话、任务和 Prompt。

## 主要功能

- 🤖 **AI 替你打电话**：写好任务（打给谁、要办什么事、想要什么结果），AI 用真实手机拨出去，自己和对方对话。
- 📞 **AI 替你接电话**：来电响铃约 3 秒后由 AI 接听，问清对方是谁、有什么事、要不要回电，并记下来；不回答问题，不透露你的信息。
- 👂 **通话中随时介入**：实时看双方对话文字，在浏览器里监听，给 AI 发新指令，随时挂断。
- 📝 **每通电话都有记录**：去电和来电的完整对话文字都会保存，随时查看，并记下拨出的号码；来电在手机提供数字来电号码时也会记下。不保存录音。
- 📱 **用你自己的手机和号码**：通过蓝牙免提连接 iPhone 或 Android，电话走手机自己的 SIM 卡，不需要云端电话服务。
- 🖥️ **Mac 或树莓派都能跑**：网页控制台管理手机、配对和通话，支持中英文切换。

同一时间只有一路通话；多部手机可以同时配对和待命。

![网页控制台：线路状态和手机列表](docs/images/console.zh-CN.png)

> **安全提示：** API 和网页控制台没有鉴权。只在 `127.0.0.1` 或可信局域网中使用。不要把端口暴露到公网。见 [SECURITY.zh-CN.md](SECURITY.zh-CN.md)。

## 目录

- [主要功能](#主要功能)
- [工作原理](#工作原理)
- [环境要求](#环境要求)
- [快速开始](#快速开始)
- [使用方法](#使用方法)
- [配置](#配置)
- [隐私与数据](#隐私与数据)
- [状态与限制](#状态与限制)
- [常见问题](#常见问题)
- [测试](#测试)
- [项目结构](#项目结构)
- [文档](#文档)
- [参与贡献](#参与贡献)
- [许可证](#许可证)

## 工作原理

```text
手机 SIM 通话
    ↕ Bluetooth HFP / SCO
server/ —— Linux/Pi 或 Mac：蓝牙、电话、任务、Prompt、Live worker
    ↕ HTTP 控制 / WebSocket 状态和 PCM
client/ —— 浏览器：设备与通话 UI，不保管模型凭据

Server ↔ GPT-Live（实时听说）↔ GPT-6 Luna（按需推理）
```

- **Server** 连接手机，管理唯一的通话线路，保存任务和对话，并为每通电话启动一个 AI worker 进程（Node.js）。
- **AI worker** 在通话和实时语音模型 `gpt-live-1` 之间传输 24 kHz PCM。语音模型可以把推理交给后端模型（默认 `gpt-6-luna`）。
- **Client** 是静态 HTML/JS 控制台。Server 在 `/` 提供它，也可以单独提供。

设计说明见 [架构](docs/architecture.zh-CN.md)。

## 环境要求

缺少下面任何一项，网关都不能完成通话。

### 硬件

- 一部有 SIM 卡、支持蓝牙免提（HFP）的手机。Android 和 iPhone 都可以。
- 一台运行网关的电脑，二选一：
  - **Mac**，使用内置蓝牙控制器。已在 macOS 26.4 和 BCM_4388C2 内置控制器上测试。其他 Mac 型号未测试。查看本机控制器：`system_profiler SPBluetoothDataType | grep -i chipset`。
  - **Linux / 树莓派**，使用 BlueZ 和 PipeWire（原生 Telephony）。见 [Linux 部署](server/pi/deploy/README.zh-CN.md)。
- 不支持 Windows。

### 软件

| 依赖 | 版本 | 用途 |
| --- | --- | --- |
| Python | 3.11+ | 网关服务 |
| Node.js | 22.13+ | AI 语音进程 |
| Xcode Command Line Tools | Mac | 构建原生蓝牙桥（`xcode-select --install`） |
| blueutil | Mac，`/opt/homebrew/bin/blueutil` | 运行时关闭系统蓝牙，退出时恢复（`brew install blueutil`） |
| BlueZ、PipeWire、WirePlumber、`pw-record`/`pw-play`/`pw-link` | Linux | 蓝牙与通话音频 |
| openssl | 仅测试 | 本地模型替身的临时证书 |

### AI 密钥

网关调用 OpenAI 实时语音接口。本项目不提供 API 密钥，请使用你自己的 OpenAI API 密钥。密钥只从网关进程的环境变量读取，不写入文件，不发给网页。

- 启动前设置 `OPENAI_API_KEY`。
- 可选：如果使用其他兼容 OpenAI 的服务地址，在 Codex 配置文件 `~/.codex/config.toml` 中设置 provider、`base_url` 和密钥变量名，网关会沿用。地址必须是普通 HTTPS URL。
- 模型说明见 [AI 配置](server/common/ai/README.zh-CN.md)。

## 快速开始

所有命令都在仓库根目录执行。

### Mac

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r server/requirements-mac.txt
npm --prefix server/common/ai ci
.venv/bin/python server/mac/native/build.py
export OPENAI_API_KEY=<你的密钥>
.venv/bin/python -m server --port 8765
```

注意：

- 运行期间，网关使用内置蓝牙控制器，**系统蓝牙会被关闭**，Mac 的蓝牙键盘、鼠标和耳机会断开。正常退出时，网关恢复系统蓝牙。
- 启动网关的终端必须能运行 `node`。使用 nvm 时，先在该终端执行 `node -v`。AI 进程使用与网关相同的 `node`。
- Mac 上网关只绑定 `127.0.0.1`。
- 在控制台中配对手机（手机 > 添加手机）。新配对可能替代手机原有的 Mac 系统配对。见 [Mac 说明](server/mac/native/README.zh-CN.md)。

### Linux / 树莓派

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r server/requirements.txt
npm --prefix server/common/ai ci
export OPENAI_API_KEY=<你的密钥>
.venv/bin/python -m server --port 8765
```

注意：

- 用运行 PipeWire 的同一用户启动网关。该用户的 `PATH` 中必须有 `node`。
- 网关需要完整仓库，不能只复制 `server/`。
- BlueZ SPA 动态库须自行构建，本仓库不包含二进制。见 [Linux 部署](server/pi/deploy/README.zh-CN.md)。
- 要在可信局域网中提供服务，加 `--host <局域网地址>`。默认是 `127.0.0.1`。

### 打开控制台

访问 `http://127.0.0.1:8765/`。也可以把控制台作为单独的静态网站运行：

```sh
python3 client/run.py
```

然后访问 `http://127.0.0.1:5173/`，在页面中填写网关地址。见 [Client](client/README.zh-CN.md)。

### 用命令行或 AI agent 控制

`cli/ai_caller.py` 不用浏览器就能控制网关：连接手机、带任务拨号、跟随对话、发送指令、按键和挂断。`skills/ai-caller/` 是使用它的 agent skill，让本机的 AI agent 可以拨打并监督一通电话。见 [CLI](cli/README.zh-CN.md)。

```sh
python3 cli/ai_caller.py status
```

## 使用方法

控制台有三个标签页：**手机**、**通话**和**通话指令**。页面顶部显示线路状态。右上角的 **中文 / EN** 可以切换语言。

### 1. 添加并连接手机

1. 在手机上打开蓝牙设置页面，让手机可以被发现。
2. 在控制台打开**手机**，点击**添加手机**，再点**扫描手机**。
3. 选择手机，点击**开始配对**。手机和控制台显示的数字相同时，两边都确认。
4. 回到列表，点击**连接**。手机显示**已连接，可拨号和接听来电**后就可以使用。

在 Mac 上，扫描前先断开所有手机。配对只需一次，以后点**连接**即可。

### 2. 打电话

1. 在手机卡片上点击**拨号**。
2. 填写**电话号码**、**这通电话要做什么**和**希望得到什么结果**。
3. 在**给 AI 的任务说明**中写清完整要求：AI 代表谁、说什么、问什么、什么时候结束通话。也可以导入 `.txt` 或 `.md` 文件。
4. 可选：选择 **AI 音色**，点击音色可以试听。
5. 点击**拨号**。网关先保存任务，再拨号。

任务示例：

```text
打电话给餐厅，订本周五晚上 7 点 2 位，姓名 Alex。
如果 7 点没有位子，6 点到 8 点之间都可以。
不要提供其他个人信息。预订确认后道别并结束通话。
```

### 3. 通话中

点击顶部的**查看这通电话**，或手机卡片上的**查看通话**。

- **实时对话**：双方的文字，比声音晚 1 到 2 秒。
- **给 AI 的指令**：输入新指令后点**发送**，例如"要一个靠窗的位子"。AI 在通话中收到指令。发送不代表 AI 一定照做。
- **监听**：点**开始监听**，在浏览器里听双方的声音。不会使用你的麦克风。
- **挂断**：结束通话。AI 不能自己挂断，任务完成后请手动结束。

### 4. 让 AI 接听来电

线路空闲且手机已连接时，来电响铃约 3 秒后自动接听。线路占用时，手机正常响铃，由你自己接。

要修改 AI 的接听内容，在手机卡片的 **⋯** 菜单中选择**来电接待语**。每部手机有自己的接待语。AI 只询问对方是谁、有什么事、是否需要回电，不回答问题。只读的**系统保护规则**始终优先。

### 5. 查看通话记录

打开**通话** > **记录**。每通去电和来电都保存了对话文字，文件在数据目录中（见[隐私与数据](#隐私与数据)）。

**通话指令**标签页是所有去电共用的指令，例如 AI 的语气和语言要求。

## 配置

在网关进程的环境中设置下列环境变量。

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `OPENAI_API_KEY` | 无（必填） | 你的 OpenAI API 密钥。如果 `~/.codex/config.toml` 设置了其他密钥变量名，网关读取那个变量。 |
| `OPENAI_BACKEND_MODEL` | `gpt-6-luna` | 通话的后端推理模型。 |
| `PHONE_DATA_DIR` | `~/.local/share/ai-caller/` | 任务、Prompt、对话和日志的数据目录。 |
| `PHONE_RECORD_CALLS` | 未设置 | 设为 `1` 时，把每通电话存成私有立体声 WAV。其他值都不保存通话音频。 |
| `PHONE_NODE` | `PATH` 中的 `node` | AI worker 使用的 Node.js。Mac 启动器自动设为它自己的 `node`。 |
| `PHONE_CLIENT_ORIGINS` | 端口 5173 上的 `localhost` / `127.0.0.1` | 单独提供控制台时额外允许的来源（逗号分隔）。 |
| `PHONE_MAC_PYTHON` | `python3` | 仅 Mac。`server/run-mac.cjs` 使用的 Python。`python -m server` 会自动设置。 |
| `PHONE_MAC_NATIVE_DIR` | `~/.cache/ai-caller/mac-native/` | 仅 Mac。原生蓝牙桥的编译输出目录。 |

`python -m server` 的命令行参数：

- `--host`（默认 `127.0.0.1`）。Mac 只接受 `127.0.0.1`。
- `--port`（默认 `8765`）。

## 隐私与数据

默认数据目录是 `~/.local/share/ai-caller/`。目录权限为 700，文件权限为 600。

网关保存：

- 任务文件和 Prompt（私有 JSON）。
- 每个会话（去电和来电）的记录和完整对话文字，位于 `conversations/<id>/`。记录包含拨出的号码；来电在手机提供数字来电号码时也包含该号码。
- 通话录音，仅当 `PHONE_RECORD_CALLS=1`。文件是 `conversations/<id>/call.wav`：24 kHz 立体声 PCM16，左声道是手机，右声道是 AI。
- 诊断日志 `logs/calls.jsonl`。日志不含电话号码、任务正文、对话文字、音频或密钥。

网关不保存：

- 通话音频，除非 `PHONE_RECORD_CALLS=1`。
- API 密钥。

对话文字包含通话内容，属于敏感数据。目前没有自动清理，也没有删除 API。需要时手动删除数据目录中的文件。

## 状态与限制

本项目处于实验阶段。

- **同一时间只有一路通话。** 线路占用时，新拨号返回 `line_busy`；线路恢复中返回 `line_recovering`；目标手机的电话状态待核对时返回 `device_recovering`。多部手机仍可配对和连接。
- **真机测试：**

  | 网关 | 手机 | AI 去电 | 来电自动接听 |
  | --- | --- | --- | --- |
  | Mac，macOS 26.4，BCM_4388C2 | iPhone | 通过 | 通过 |
  | Mac，macOS 26.4，BCM_4388C2 | Android | 通过 | 未测试 |
  | 树莓派 4，Debian 12，PipeWire 1.2.7 | Android | 通过 | 未测试 |
  | 树莓派 4，Debian 12，PipeWire 1.2.7 | iPhone | 仅较早版本 | 未测试 |

- **Mac：** 网关只保持一部手机连接。连接由网关发起，手机不能主动连接 Mac 网关。其他 Mac 控制器未测试。
- **AI 不能挂断。** 请在控制台或通过 API 结束通话。
- **未完整测试：** 控制台的双方监听、文字指令的效果和长任务通话。首次监听可能有噪音，原因未查明。
- **音频：** 网关使用 20ms 帧和有界队列，但不保证完全没有卡顿。
- **Prompt 安全：** 保护 prompt 降低泄露风险，但不能保证模型始终遵守。
- **没有鉴权。** 见 [SECURITY.zh-CN.md](SECURITY.zh-CN.md)。

## 常见问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 拨号后马上失败，错误为 `audio_peer_closed` | AI 进程没有启动：找不到 `node`，或没有密钥 | 确认终端能运行 `node -v`，并已设置密钥。在 `~/.local/share/ai-caller/logs/calls.jsonl` 中查找 `worker_exit`。 |
| 启动报 `system Bluetooth did not release the controller` | blueutil 不在 `/opt/homebrew/bin/`，或系统蓝牙无法关闭 | 安装 blueutil。关闭占用蓝牙的应用后重试。 |
| Mac 上手机显示未连接 | Mac 网关不接受手机主动连接，连接由网关发起 | 在控制台中选择手机，点击“连接”。 |
| 拨号返回 `ai_model_unavailable` | 网关无法与实时语音模型建立会话（密钥错误、模型不可用或没有网络）。网关没有拨号。 | 检查 API 密钥、接口地址和模型，然后重新拨号。 |
| 拨号返回 `ai_provider_not_configured` | 网关进程没有 API 密钥 | 在启动网关的环境中设置 `OPENAI_API_KEY`，然后重启网关。 |
| 拨号返回 `line_busy` | 已有通话在进行，网关只有一条线路 | 等当前通话结束，或先挂断。 |
| 扫描找不到手机 | 手机没有处于可被发现状态 | 扫描期间保持手机的蓝牙设置页面打开。在 Mac 上先断开所有手机。 |
| Linux：连接返回 `phone_operation_timeout`，或 `bluetoothctl connect` 提示 `Operation already in progress` | bluetoothd 卡在之前的一次连接上 | 执行 `sudo systemctl restart bluetooth`。仍不行时，从手机的蓝牙设置里主动连接一次。 |
| 来电没有被接听 | 线路占用、手机未连接或手机尚未就绪 | 确认手机显示**已连接，可拨号和接听来电**，并且没有其他通话。 |
| 电话接通但 AI 不说话 | AI 进程连不上模型 | 检查密钥和网络，在 `logs/calls.jsonl` 中查找 `operation_failure`。 |

## 测试

全部离线检查使用同一个命令。测试不会打开蓝牙、读取模型密钥或拨打电话。真实 worker 测试使用本地 TLS 模型替身，需要 `openssl`，临时证书只写入系统临时目录。

```sh
.venv/bin/python -m pip install -r server/requirements-test.txt
npm --prefix server/common/ai ci
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/check.py
```

该命令并行运行全部 Python 测试、Node 测试、TypeScript 检查和 Client 语法检查。任一检查失败、缺少依赖或 Python 测试为空，命令都会失败。GitHub Actions 在每次推送和 PR 时，在 Ubuntu 和 macOS 上运行同一命令。

单独运行某一部分：

```sh
PYTHONPATH=.:server PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s server/tests -v
# 安装 Mac 依赖后：
PYTHONPATH=.:server PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s server/tests_mac -v
npm --prefix server/common/ai run typecheck
npm --prefix server/common/ai test
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m unittest discover -s server/common/ai/tests -p 'test_*.py' -v
```

## 项目结构

```text
server/               网关服务（python -m server）
  common/             共用 API、任务、配对、会话、监听、来电自动接听
    ai/               Node.js AI worker（GPT-Live 会话）及启动器
  mac/                Mac 适配：内置 HFP/SCO、配对
    native/           原生蓝牙桥及构建脚本
  pi/                 Linux 适配：BlueZ、PipeWire Telephony
    deploy/           Linux 常驻服务的 systemd 和 WirePlumber 文件
  phone_gateway/      旧 CLI 的兼容层
  tests/, tests_mac/  离线测试
client/               静态网页控制台（index.html、assets/、run.py）
cli/                  给脚本和 AI agent 用的命令行客户端（ai_caller.py）
skills/ai-caller/     使用 CLI 的 agent skill
scripts/              check.py（全部离线检查）、音色样本工具
docs/                 架构与设计说明
```

## 文档

- [Server 与 API](server/README.zh-CN.md)
- [网页控制台](client/README.zh-CN.md)
- [AI 配置](server/common/ai/README.zh-CN.md)
- [Mac 内置蓝牙](server/mac/native/README.zh-CN.md)
- [Linux 部署](server/pi/deploy/README.zh-CN.md)
- [架构](docs/architecture.zh-CN.md)
- [蓝牙多路通话复用探索记录](docs/bluetooth-multiplexing-exploration.zh-CN.md)

## 参与贡献

欢迎贡献。请先阅读 [CONTRIBUTING.zh-CN.md](CONTRIBUTING.zh-CN.md)。报告安全问题请按 [SECURITY.zh-CN.md](SECURITY.zh-CN.md) 操作。所有参与者须遵守 [行为准则](CODE_OF_CONDUCT.md)。变更记录见 [CHANGELOG.md](CHANGELOG.md)。

## 许可证

[MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)。这是源码可得（source-available）许可证，不是 OSI 开源许可证。

此变更之前的版本按 MIT 许可证发布。这些贡献的 MIT 声明保留在 [LICENSES/MIT.txt](LICENSES/MIT.txt)。
