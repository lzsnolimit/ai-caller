[English](README.md) | 简体中文

# 命令行客户端（CLI）

`cli/ai_caller.py` 用于在终端、脚本或 AI agent 中控制运行中的网关。它只用 Python 标准库（Python 3.9+），和网页控制台用同一套 HTTP API。每条命令输出一个 JSON 对象。

```sh
python3 cli/ai_caller.py status
```

默认网关地址是 `http://127.0.0.1:8765`。网关在另一台机器上时（例如树莓派），保存一次它的地址：`python3 cli/ai_caller.py server http://<地址>:8765`。地址保存在 `~/.config/ai-caller/cli.json`。优先级：`--server URL`、环境变量 `AI_CALLER_URL`、保存的地址、默认地址。CLI 不走代理。API 没有鉴权，见 [SECURITY.zh-CN.md](../SECURITY.zh-CN.md)。

## 命令

| 命令 | 作用 |
| --- | --- |
| `server [URL] [--reset]` | 显示网关地址。带 URL 时：确认它能连通，然后保存，供之后的命令使用。 |
| `status` | 线路、已配对手机和当前通话。 |
| `scan` | 扫描停在蓝牙设置页的手机（约 10 秒）。 |
| `pair 地址或名称 [--code C]` | 配对新手机并连接。输出配对码。 |
| `remove --device D` | 删除手机的配对。 |
| `connect [--device D]` | 连接已配对的手机，等到可以拨号。 |
| `disconnect [--device D]` | 断开手机。 |
| `call 号码 --purpose P --outcome O (--context 文本 \| --context-file 路径)` | 需要时先连接手机，保存任务，然后拨号。输出会话 `id`。 |
| `listen [--after 游标] [--timeout 秒] [--settle 秒] [--follow]` | 等待新的对话文字。 |
| `say 文本` | 给 AI 发新指令。默认短暂等待回执（`--no-wait` 跳过）。 |
| `keys 按键 [--gap 500\|1000]` | 在通话中按键（DTMF）：1 到 32 个键，`0-9`、`*`、`#`。 |
| `transcript` | 已保存的对话文字。 |
| `hangup` | 结束通话。 |

- `--device` 是蓝牙地址或手机名称。不写时，用唯一已连接的手机，或唯一已配对的手机。
- `--conversation ID` 为 `listen`、`say`、`keys`、`transcript`、`hangup` 指定会话。不写时，用占用线路的通话。
- `--context-file -` 和 `say --file -` 从标准输入读取。
- `pair`：手机必须停在蓝牙设置页。数字比对时，网关一侧自动接受，拿手机的人在手机上接受。配对结束后输出才显示配对码：请把它和手机上显示过的配对码对比；如果不同，或手机没有显示过配对请求，运行 `remove`。`--code` 只用于手机要求输入密码或 PIN 的情况。
- 通话期间 `scan` 和 `pair` 返回 `line_busy`。

退出码：0 成功，1 错误，2 用法错误。错误时输出 `{"error":"<code>"}`，code 是网关错误码。`say` 和 `keys` 的 `status` 为 `rejected`、`partial`、`cancelled`、`unknown` 时，退出码也是 1。

## 监听

```sh
python3 cli/ai_caller.py listen --after 0 --timeout 30
```

```json
{"conversationId":"...","state":"active","ended":false,"cursor":12,
 "lines":[{"role":"caller","text":"Press 1 for English."}]}
```

`listen` 在以下情况返回：有新文字且双方安静了 `--settle` 秒（默认 0.7）；通话结束；超时。下一次用返回的 `cursor` 作为 `--after`。`--follow` 不退出：每个结果输出一行，直到通话结束。

CLI 使用长轮询（`GET /v1/conversations/{id}/transcript/wait`）。文字一到，网关就返回，所以 CLI 只增加 settle 这段延迟。文字停在句子中间时，`listen` 会再等一次（1.5 秒）等后半句。连续讲话最多按 8 秒一段返回。结果带 `"partial": true` 表示停在句子中间，后半句在下一个结果里。文字本身比声音晚 1 到 2 秒。

## Agent skill

`skills/ai-caller/` 是使用本 CLI 的 agent skill：连接手机、带初始上下文拨号、跟随对话、发送指令和按键。给 Claude Code 安装时，链接该目录：

```sh
ln -s "$PWD/skills/ai-caller" ~/.claude/skills/ai-caller
```

通话中的语音 AI 始终自己实时回答对方。Agent 是监督者：它的指令比语音晚到。要通话快，请把需要的事实都写进初始上下文。
