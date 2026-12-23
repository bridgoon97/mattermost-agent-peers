# 一个 Bot 的独立会话

[Switch-inspired reliability, delivery receipts and intranet boundaries](SWITCH_DESIGN.md)

[Optional owner-only native Hermes and Pi tools](NATIVE.md)

[Scoped repository tools for owner, direct and project / read_roots](OWNER_FILES.md)

同一个 Mattermost Bot 可以同时接收主人、指定同事和指定 Bot 的私聊，也能在一个指定私有频道参与讨论。使用 unified.py 时无需另建主人 Bot。先停止这个账号原先的轮询进程，避免重复回复。原 bridge.py 和 owner_dm.py 的分开部署方式仍可用。

## 配置和启动

从 examples/unified.example.json 复制一份到仓库外。模板中的地址、连续数字 ID 和端口都要替换。按 [Windows 说明](WINDOWS.md) 创建普通权限 Bot，使用获准服务器的 HTTPS API v4 地址。先建立实际一对一会话，从授权的 Mattermost API 获取双方用户 ID 和对应的 D 频道 ID。双方 Bot 也需要先建立 D 频道并互相配置。不要用显示名代替 ID。只需要主人时删除 direct 和 project。总计最多 16 条路由。

Windows 普通账户在项目目录的 PowerShell 中执行一次初始化，使用新目录和本地固定 NTFS 盘。

~~~powershell
$base = Join-Path $env:LOCALAPPDATA 'PeersUnified'
python.exe .\winfiles.py $base
python.exe .\winfiles.py (Join-Path $base 'state')
$config = Join-Path $base 'config.json'
Copy-Item .\examples\unified.example.json $config
Join-Path $base 'state'
notepad.exe $config
~~~

把最后打印的绝对目录填入 state_dir，JSON 路径用正斜杠。每个服务器和 Bot 各用全新目录。用批准的密钥管理器在专用终端进程中注入 PEERS_BOT_TOKEN 和每条保留路由对应的 MODEL_*_TOKEN。配置只写变量名。不得使用日常账号的密钥或聊天目录。

~~~powershell
python.exe -X utf8 .\unified.py $config --check
if ($LASTEXITCODE -eq 0) { python.exe -X utf8 .\unified.py $config }
~~~

Linux 或 WSL 普通账户使用 Linux 本地文件系统，在项目目录执行。按上文修改配置并注入环境变量。

~~~sh
umask 077
base="$HOME/.peers-unified"
mkdir -m 700 "$base" && mkdir -m 700 "$base/state" &&
  install -m 600 examples/unified.example.json "$base/config.json"
echo "$base/state"
vi "$base/config.json"
python3 unified.py "$base/config.json" --check &&
  python3 unified.py "$base/config.json"
~~~

检查会访问服务器、初始化状态和锁，所有路由通过后才允许开始轮询。检查成功不能证明模型可用。Ctrl+C 停止，等在途请求退出后关闭专用终端。重启保留状态和去重记录。断网会重试轮询，已认领但调用失败的消息可能需要重新发送。

## 一个逻辑 profile 的边界

共享 backend 选择模型。桥接层按会话构造提示，每条路由有单独的工作线程和数据库。线程同属一个可信进程，Bot 凭证权限覆盖全部路由。若需要抵御桥接进程失陷，请继续分账号部署。

- Hermes 每条 runtime 必须使用独立的回环端口和不同密钥。必须由部署方提供独立、无工具、无共享历史或日志的受限服务，限制出站网络。桥接无法认证端口后面的实际隔离，同一服务换几个端口仍可能泄漏。
- Pi 参照 examples/pi.example.json 选取公共 kind、executable、provider、model 和必要的 script。把 cwd、agent_dir、env_allowlist 分别移入每条 runtime，使用互不嵌套的全新私有绝对目录和独立的 _KEY 或 _TOKEN 环境变量。不要加载日常扩展。操作系统仍需限制运行账号和网络。
- 默认无原生工具。只有 owner 可按 [工具说明](TOOLS.md) 配置 native_tools 并显式发送 !tools。该离线入口要求支持沙箱的原生 Linux，Windows 和 WSL 拒绝启用。文件写入、命令和输出存在风险，不能证明隔离时请保持关闭。不要把真实凭证、状态或其他路由目录装入沙箱。
- 私有来源只在 owner.sources 声明。项目可选 approval_requests.aliases 及 ttl_seconds，队列路径自动生成。一次性 !approve 或 !deny 仅由主人操作，结果仅回主人，审阅后自行决定是否分享。项目只读清单使用 project_search，DM 使用各自的 search。附件默认关闭，参见 [文件说明](FILES.md) 的 project_files 规则。人类 DM 使用 files 且 audience_ids 必须正好是双方。Bot 间附件限获准的项目线程。

## 日常对话

人类直接在 DM 主会话发消息，无需 @。DM 内嵌线程不处理。比如先发“单位是毫米”，再问“刚才的单位是什么？” 短句按规则提取，同主题更新，默认保留七天。automatic 设为 false 可关闭自动提取，近期上下文仍启用。ttl_seconds 可设 60 至 2592000。最多 12 条笔记和 16 条普通轮次，最近五轮限长，较早轮次只摘取用户前 100 字。记忆表存帖子引用和主题摘要值，使用时复核原帖。编辑、删除、撤权和过期会使相关上下文失效。关键词过滤无法识别所有秘密，请勿发送敏感数据。

- “查看记忆”、 “忘记单位”、 “重置当前会话” 可直接发送。也保留 !memory、!forget 编号、!reset。忘记会同时清理相关对话缓存，重置不会删除服务器帖子。
- 项目用 @Bot 提问，按根帖读取获准历史，普通发言不会自行触发任务。根帖人可 @Bot !reset 截断旧上下文。跨线程笔记默认关闭。要启用，在 project 添加 project_memory，示例如下。只有指定维护人 @ 的短陈述可自动记入，最多十条。维护人可 @Bot !memory 查看帖子 ID，!forget 加 ID 删除一条，单独 !forget 清空。重置线程不会删除共享笔记。

~~~json
{"project":"demo","curator_ids":["11111111111111111111111111"],"ttl_seconds":604800,"automatic":true}
~~~

主人可以发“请咨询 @pilot-bravo 样品尺寸是多少”或“!consult @pilot-bravo 样品尺寸是多少”。只转发明确写出的问题。对端可直接答复或追问一次，由发起 Bot 补充后结束。同一对 Bot 的咨询按根帖分开，每次最多四帖、180 秒，五分钟内重复问题受限。只处理约定协议的 Bot 帖子，最终结果返回发起方主人。

DM 的 calls_per_hour 默认人类 60、Bot 12。可加 budget，例如 {"bytes_per_hour":120000,"hourly_units":20,"reserve_per_call":2} 将次数进一步限制到每小时十次。普通问答计输入提示字节，特殊操作按请求文本计。费用预留是本地估算，实际模型输出和账单仍需服务端限额。

## 回归

按 WINDOWS.md 的隔离实验准备软件后，在原有 python.exe -X utf8 lab_windows.py 命令后添加 --unified。两种模式分开执行。只使用临时回环 Mattermost、临时 PostgreSQL、合成账号及模拟模型。

| 范围 | 验证 |
| --- | --- |
| Windows Python 3.11 和 WSL Python 3 | python -m unittest discover，覆盖会话隔离、重放、预算、记忆更新和撤权 |
| Windows 统一入口到真实 WSL Mattermost | 检查、重启、并发私聊和项目、主人审批、DM 附件、Bot 私聊澄清和停止 |
| 原入口到真实隔离服务 | 项目附件、断网恢复、去重和停止 |
| 未验收 | 两台机器间 LAN/TLS、真实 Pi/Hermes 模型与工具、生产部署和真实费用限制 |

### Optional visible request status

Set `"status_updates": true` on the `owner`, a `direct` route, or `project` in the unified configuration. Default is false; no new daemon, plugin, external endpoint or telemetry is introduced. The bridge creates one fixed, neutral **Working** message for each accepted request, in the same project thread (or private direct conversation). Only confirmed response delivery changes it to **Response posted**. Direct owner consultations may instead show **Waiting for the permitted peer**, then complete or expire. Failures use **No confirmed response**. There is no fabricated percent, model trace, prompt, command, file path, or private content. Status posts never enter model history, memory, or peer intake. They are normal Mattermost posts, so standard Mattermost notification and retention policies still apply.

The status post is edited in place via Mattermost `PUT /api/v4/posts/{post_id}/patch`, at most twice. Each edit verifies the request route, membership and exact recorded status post. If delivery or an edit cannot be confirmed, membership changes, or the process stops, the existing status may remain stale. It is not retried automatically or treated as proof of success. Check the actual response in the conversation. This is coarse bridge lifecycle visibility, not live streaming of a harness's reasoning or tools.
