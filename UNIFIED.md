# 一个 Bot 的独立会话

[中文指南：管理员部署、Agent 配置、权限和日常使用](ADMIN_USER_GUIDE.zh-CN.md)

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

项目也可选择 `"automatic":"model"`。模型在正常回答的同一次调用中，可选返回 `remember_post`，值必须等于当前请求的 `candidate_post`。缺失或无效时不自动保存，不回退到关键词匹配。只有明确提及 Bot、被静态授权的维护者、最多 320 字的普通单行陈述才会获得候选 ID。带问号、命令前缀或常见敏感词的消息会被过滤。过滤无法识别所有秘密。附件、工具结果、对端 Bot、临时调用权和未确认投递不能产生模型笔记。

模型模式只保存原帖指针、过期时间等元数据以及原帖与受众的组合摘要值。复用前检查原帖、受众、作者身份和原线程调用权。每条获选消息单独计数，不自动合并或替换旧结论。切换自动模式会清除旧模式的自动笔记。配置与撤回示例见[中文指南](ADMIN_USER_GUIDE.zh-CN.md)。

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

Set `"status_updates": "reaction"` for a lightweight working eyes reaction on the original post and a one-shot typing signal. Existing `true` retains the detailed status-post mode below, and `false` (omitted default) disables new status. New samples opt into reaction mode. On the `owner`, a `direct` route, or `project` in the unified configuration, choose the desired mode;  no new daemon, plugin, external endpoint or telemetry is introduced. The bridge creates one fixed, neutral **Working** message for each accepted request, in the same project thread (or private direct conversation). Only confirmed response delivery changes it to **Response posted**. Direct owner consultations may instead show **Waiting for the permitted peer**, then complete or expire. Failures use **No confirmed response**. There is no fabricated percent, model trace, prompt, command, file path, or private content. Status posts never enter model history, memory, or peer intake. They are normal Mattermost posts, so standard Mattermost notification and retention policies still apply.

The status post is edited in place via Mattermost `PUT /api/v4/posts/{post_id}/patch`, at most twice. Each edit verifies the request route, membership and exact recorded status post. If delivery or an edit cannot be confirmed, membership changes, or the process stops, the existing status may remain stale. It is not retried automatically or treated as proof of success. Check the actual response in the conversation. This is coarse bridge lifecycle visibility, not live streaming of a harness's reasoning or tools.

## Address permissions and owner-reviewed temporary thread permissions

**Addressing** answers who may invoke this bot; **read access** answers what configured local files that allowed person may ask it to read. Neither grants shell, write, native owner tools, nor a route into another person's DM. Project channels must be private and the entire audience must match the configured ceiling. The owner is the exact configured full-human account in the exact two-member DM.

### Permanent configuration (operator edits config, restarts and runs `--check`)

- Project `human_ids`/`peers` define the maximum verified audience, not file permissions. `addressing` is optional: map exact Mattermost account IDs (human or bot) to `"all"`, or to a list of exact human-started root-post IDs. An omitted ID or `[]` is denied. New projects without a human allowlist default to the owner alone with no peer bots. Older configurations with explicit `human_ids`/`peers` and no `addressing` retain their explicit allowlist behavior; add an explicit `addressing` map to switch to deny-by-default within that ceiling. Existing direct routes are exact two-person conversations; set `"addressing": false` to disable a coworker or bot DM. Owner DM cannot be disabled by that flag. No dynamically discovered coworker route is created.
- `temporary_read_roots` maps short aliases to **absolute local directories already approved for potential shared release**. It is separate from ordinary project `read_roots`, and empty by default. Do not overlap those roots: existing `read_roots` are already available to address-authorized project requests. Use non-sensitive, explicitly approved data only. Existing OS path checks still apply to the temporary root.
- `allow_temporary_addressing: true` enables the special `address` capability for human actors inside the configured project ceiling only. The default is false. This capability allows asking the bot in the specific thread; it never opens a directory. Bots can be permanently scoped by `addressing`, but cannot request temporary grants themselves.

### Human workflow / 中文示例

1. In the authorized private project thread, ask `@pilot-alpha request permission extra 15` or `@pilot-alpha 申请权限 extra 15 分钟`. Replace `extra` with a configured root alias. For a human presently denied addressing, use `@pilot-alpha 申请权限 address 15 分钟` if the operator enabled temporary addressing. Other denied requests cannot wake the model. Valid requests queue metadata and a private owner preview; they do not read files.
2. The verified owner DM automatically receives a preview naming requester, channel, thread, exact whole audience, capability/root alias, duration and single-use confirmation. To regenerate a preview, say `review grant <request-id>` or `查看申请 <申请ID>`. Confirmation must name the returned exact request ID and 16-character code: `confirm grant <request-id> <code>` or `确认授权 <申请ID> <确认码>`. The code expires after five minutes, cannot be replayed, and may be revoked. Unconfirmed requests expire after fifteen minutes. Grants run for 1–60 minutes (15 default), not indefinitely. Natural language can ask for clarification; it does not grant arbitrary access.
3. Only that verified requester, in the same root thread with the same audience, can ask `@pilot-alpha use grant extra read extra/report.md` or `@pilot-alpha 使用授权 extra 读取 extra/report.md`. The browser retains the existing read/search/list boundaries, prompts and scope checks. A grant for `address` permits normal addressing but does not enable any extra read root. A file grant does not automatically grant addressing.
4. The owner can say `查看权限`, `权限列表`, `权限审计`, `permissions`, `permission audit`, or `permission audit 2`/`权限审计 2` for another page. This gives current/recent grants and recent metadata-only changes or denied reasons. `revoke grant <request-id>` or `撤销授权 <申请ID>` immediately disables future grant use. Pending and active grants are capped; records age out after 30 days and audit stores at most about 2,000 events. IDs, timestamps, aliases, action/reason and a configuration digest are retained, not prompts, file text or raw directory paths; confirmation codes are hashed and single-use.

**Read release boundary:** grant verification pins requester, exact root, configured capabilities and current complete audience. Any recipient change, stale source, root/config change, expiration or revocation prevents further grant reads/releases. This is authorization to disclose to *all listed project recipients*, not a private reply to one requester. Do not approve if only one person may see the contents; use a separately configured recipient DM instead. Existing posted results remain visible according to Mattermost retention, and cannot be recalled by revoking a grant. Grant-derived result posts are excluded from general model thread history. No temporary grants for unthreaded direct routes, no automatic path escalation, no arbitrary shell/writes, and no model-created approvals. The server membership/ACL race between the final recheck and actual post remains possible; use narrowly scoped private channels, not untrusted administrators.

The bridge exposes no new network endpoint. The permission store is an additive private local SQLite database scoped to the individual bot/owner/project. Permanent human/bot/channel rules remain operator configuration, not free-form privilege mutations from chat.

### Web/Desktop post metadata compatibility

Mattermost Web/Desktop may attach `current_team_id` and `disable_group_highlight` to an otherwise ordinary text post. The bridge accepts only these typed client metadata fields (bounded string and boolean) without treating them as credentials. They do not influence sender identity, channel/thread membership, owner role, file roots, or grant scope. Unknown fields, webhook or attachment props, and bridge-internal status/result/protocol fields on human posts remain denied. Bot messages can use the one explicit protocol field validated by their existing peer route; a human cannot manufacture a peer chain by setting props. System, edited, deleted or unauthorized posts still cannot invoke a privileged action. Verified file attachment workflows retain distinct route checks. This applies to owner approval/audit, native harness and explicit offline tools, repository browsing and project addressing; no permissions or new network access are added.

Natural directory continuation: send `下一页` or `继续列出` in the same authorized DM or `@bot 下一页` in the original project thread. No continuation token is displayed; the previous explicit token syntax remains accepted if available. For a temporary directory grant, use `@bot 使用授权 <alias> 下一页`, which binds the cursor to the same verified grant and fails closed after revocation. `帮助`, `查看可用目录`, `查看可用Agent`, `你在忙吗` return current route capabilities only. See [OWNER_FILES.md](OWNER_FILES.md) and [SWITCH_DESIGN.md](SWITCH_DESIGN.md).

### Less intrusive status and natural directory continuation

Set `"status_updates": "reaction"` on a route for a working hourglass on the original request and a brief typing signal. No state posts or success markers are produced. `true` retains the old detailed status-post mode; `false` or omitted disables new signals. Restart/reconnect reconciles only that bot's recorded markers. See [SWITCH_DESIGN.md](SWITCH_DESIGN.md) for caveats. Directly send `下一页` / `继续列出`, or `@bot 下一页` in the same project thread; no user-visible continuation token. A temporary grant uses `@bot 使用授权 <alias> 下一页`, with revalidation. `帮助`, `查看可用目录`, `查看可用Agent`, `你在忙吗` report only current-route capabilities.

### Optional project follow-up and shared reference catalog

`project.auto_follow: true` (default false) allows a new ordinary no-mention text reply by the same verified human in the original thread, only after a prior explicit @ request received a confirmed reply. It requires unchanged audience/source, complete bounded thread evidence and no other configured bot mention or reply; multiple bots or incomplete evidence require explicit @. System, edited/deleted, attachment, old/replayed and bot posts do not establish automatic follow-up. `project.reference_catalog` maps already authorized `read_roots` aliases to short nonsensitive descriptions; `@bot list-references` / `查看共享资料` lists aliases, not absolute paths. It supplies metadata only to ordinary project model requests. Files remain on-demand, with existing verified audience/read checks; no owner DM or other project inherits the catalog.

### Optional bounded local FIFO

Set `task_queue: true` on `owner`, a `direct` route or `project` (default false). Each configured route has its own durable FIFO of at most 16 pending requests and one executing turn. The bridge first verifies and enqueues newly admitted posts, handles cancellation controls in the fetched batch, then starts at most one queued task per poll. The queue stores only post ID, actor, channel/root, audience scope, source digest, timestamps and state; the original text is reread and checked immediately before execution. No automatic history replay. Pending original requests expire after 180 seconds. Queued marker is the bot's hourglass; working uses the configured `status_updates` mode (reaction by default when queue enabled).

In your DM, say `查看队列` / `我的任务` or `取消任务 <post-id>`; in a project, use `@bot 查看队列` / `@bot 取消任务 <post-id>` in the original thread. Without an ID, cancel only if exactly one matching own queued task exists; otherwise list your IDs. Controls verify sender, channel, original thread and audience; cannot cancel someone else's task. A cancellation confirms only that the task never started. Running or ambiguous tasks cannot be interrupted here, so do not treat cancellation as a kill signal. No other sessions, shell commands or training processes are touched.

A restart marks existing running tasks `uncertain` and never runs them again automatically. Never-started queued tasks may resume only before expiry with unchanged source/scope and current verification; invalidated tasks expire. A normal confirmed reply marks done; no confirmed reply means uncertain. Explicit listing shows current actor's metadata including uncertain state, not other people's tasks. Unresolved uncertain rows retain an upper admission limit of 128; terminal metadata ages out after seven days or a bounded recent history. An operator must reconcile unresolved uncertain requests with the actual conversation before maintenance; never reset state just to replay a task. Queued marker cleanup is best-effort and retries on polling/reconnect. Existing `task_queue:false` keeps the original immediate serial intake.
