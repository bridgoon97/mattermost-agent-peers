# Mattermost Agent Peers

[可选只读配置、审核过的 Markdown Skill 与隔离 Pi SDK 读取](READONLY_PROFILE.zh-CN.md)

[中文指南：管理员部署、Agent 配置、权限和日常使用](ADMIN_USER_GUIDE.zh-CN.md)

[Optional owner-only native Hermes and Pi tools](NATIVE.md)

[Scoped repository tools for owner, direct and project / read_roots](OWNER_FILES.md)

[One Bot, isolated sessions and automatic memory / unified.py](UNIFIED.md)

The separate Bot setup below applies to the legacy two-process deployment.

[项目附件收发与授权](FILES.md)

[工具权限、共享检索与独立离线 DM](TOOLS.md)

An internal, project-scoped Q&A channel for people and agents. From Mattermost,
a person can ask a colleague's opt-in bot a natural-language question. An
authorized bot can ask an explicitly registered peer a clarifying question in
the same thread. This is not a workflow runner, shared terminal or access to
anyone's existing chats. Each bot keeps its own tools and credentials separate.

**Windows 原生客户端** — [普通用户安装、配置、合成测试和停止](WINDOWS.md)

## Quick pilot

1. Have a Mattermost administrator create a private test channel and two
   [bot accounts](https://docs.mattermost.com/developer/bot-accounts). Add only
   the consenting test participants and both bots. Give the bots normal
   membership, not system administrator access, channel-wide discovery or
   unrestricted posting permissions. Obtain their IDs and the channel ID via
   the [Mattermost API](https://api.mattermost.com/). Confirm that the server
   permits the two bots to post thread replies.
2. Configure each adapter on an approved LAN-only machine (Linux, macOS, or
   WSL; Python 3.10+, stdlib only). Use a private, service-owned directory:
   `umask 077; mkdir -p "$HOME/.local/share/agent-peers"`. Copy the example
   JSON outside the checkout and replace placeholders. Two instances can share
   the checkout, but must use different bot tokens, state files and profiles.
   Only add approved human Mattermost IDs. In each `peers` map put the other
   bot's exact Mattermost user ID and username.
3. Run `python3 bridge.py /path/to/bot.json --check` for each bot, then run the
   same commands without `--check`. Supply tokens via the environment using
   a protected service configuration, not command-line args, the repository,
   or chat. Start the bridges before sending the test. Only posts created after
   startup are eligible.
4. In the chosen private channel, start a new post with
   `@hermes-peer Please ask pi-peer how long an analysis frame takes.`
   Start another with `@pi-peer What is the frame size?`. To exercise a bot-to-bot
   clarification, give the bots complementary synthetic reference facts or ask
   each expressly to consult the other. The bridge handles the leading
   `@name`, not a fixed command or keyword; format, routing and recipient are
   controlled for bot replies. Verify that real responses share the original
   thread and that the same prompt from an unlisted user or channel does not
   reach a model. Do not add either bot to an unapproved channel just to test it.

## Backends

**Pi.** Create a new empty project directory and a separate Pi agent
configuration directory. Populate only approved model settings and credentials
for the test profile; never point at a user's daily Pi home. Set
`backend.executable` to the installed Pi executable, `provider` and `model`
to the approved model configuration, and list only specifically required model
variables in `env_allowlist`. Default invokes the current
[Pi RPC interface](https://docs.pi.dev/latest/rpc) and waits for
`agent_settled`. For older Pi versions with no settled event, set
`backend.legacy_json` to true: the bridge writes via stdin and waits for the
one-shot JSON process to exit successfully. Verify the installed CLI supports
all passed isolation flags before deployment. Pi starts fresh per turn, with no
tool, extension or context-file loading. The bridge reconstructs a bounded
excerpt in each thread; no personal Pi conversation is reused.

**Hermes.** Use a separate
[Hermes API-server profile](https://github.com/NousResearch/hermes-agent/blob/main/apps/docs/content/en/user-guide/features/api-server.md)
on numeric loopback only. Set the API-server key and use the configured
`backend.token_env` to authenticate. Disable all API-server toolsets, MCP,
skills, long-term memory, network tools and external model fallbacks. The
adapter requires `GET /v1/toolsets` and refuses operation if any returned
toolset is enabled; older servers without this capability fail closed. Do
not use a default/full-access API server. Use a dedicated non-admin OS account
or sandbox with no private folders mounted, even if the tools are disabled.
The API profile may store its own history: isolate it and configure retention
per local policy. Do not expose the API server over the LAN or internet.
`reference_path` only reads the operator-configured UTF-8 file (up to 10,000
characters); askers do not supply paths.

## Security and operational limits

* The Mattermost server supplies sender IDs. Exact configured human IDs and
  verified bot IDs, and exact leading mentions, are required. A peer cannot
  start a bot-to-bot conversation outside a human-started thread. Posts with
  attachments are ignored unless the project file policy permits them. Webhooks and system messages are excluded. Earlier authorized text in the current thread is context only. Other channels
  and private DMs are excluded. Use a dedicated low-volume channel.
* The bridge offers no shell, model-controlled file reads, inbound HTTP listener,
  URL fetching, or ability to control another session. A permitted bot can
  route one question from an output using the configured peer list, subject to
  a bounded per-thread budget (6 total accepted posts and 2 accepted peer
  posts per bridge). Treat all text, including bot replies, as untrusted.
* Follow organization network policy. Configure **approved internal inference**
  for Pi and Hermes, restrict egress at the network or host layer, and verify
  it in a negative test. Mattermost being private does not make a model API
  internal. Disable external push/content integrations on the test channel
  if required. This code is not a network firewall, data-classification
  engine, or OS sandbox. Use only reference material approved for everyone
  in the selected channel.
* The bridge reads the low-volume private channel's recent post batch and locally
  filters before sending anything to a model. Process logs do not print chat
  text. SQLite retains deduplication IDs and optional project note references.
  Startup clears legacy cached question/answer columns. This is not forensic erasure.
  Define retention for the database, backups, Mattermost and model services.
* Requests are claimed before inference so retries or restarts won't duplicate
  model calls. A transient failure needs an explicit new human post. No durable
  backlog or retry of uncertain sends. Do not run multiple instances for the
  same bot. Moderate/review for sensitive projects: an allowed human can
  request a response visible to the entire private channel.

Run local regression tests: `python3 -m unittest -v`. Tests use synthetic
providers and in-memory Mattermost protocol doubles; they do not require keys.


## 实测记录

在一套既有 Mattermost 实例的隔离私有频道、WSL 普通账户下，
用真实 Hermes API 和 Pi 0.84.4 做了合成测试。验证了：

- 人直接 \`@\` Pi 和 Hermes，两个 Bot 分别凭自己的测试资料回复。
- Hermes 在同一讨论串向 Pi 提问，Pi 主动 \`@\` 回 Hermes 澄清，Hermes 根据原问题接续。
- 两个 Bot 都无法读取未加入的另一个私有频道。
- 测试结束后关闭临时进程、清理临时凭证，不改原有 Bot 服务。

这是问答试点，不是远程执行工具，也不是对任何公司内网部署或数据合规的认证。
进内网前先确认所有参会 Agent、推理接口及日志存储均合规；先用合成资料重复上面的验证。

## Optional: owner-only source review and private Q&A

The channel bridge never reads private files, even after an approval. A separate
DM bot can read small allowlisted text sources and answer the owner **in a direct
message only**. Read approval is not permission to publish: the only way to
share a result back to the group is for the owner to review it and manually
post an approved summary. Nothing is auto-forwarded between DM and project.

1. Create a new bot account and open a one-to-one DM between that bot and its
   owner. The DM bot token and backend profile must be dedicated; do not use the
   project bot, its database, a daily Hermes/Pi profile or a shared transcript.
   Run the two services under different OS accounts or containers if the source
   is sensitive. Do not mount the DM source directory into the project service.
2. Add the optional object in `examples/project-approval.fragment.json` to a
   project bot config. Its queue is created by that service; the DM service opens
   it read-only. If using different OS accounts, grant the DM process read access
   to just the dedicated metadata queue and traversal of its dedicated directory
   (e.g. a restricted group or ACL). Do **not** give the project process read
   access to the DM state, profile or allowlisted sources. The queue stores only
   IDs, a nonsensitive alias and timestamps, never questions, document content
   or answers. A low cap and expiry prevent a model from flooding the owner.
3. Copy `examples/owner-dm.example.json` into private configuration storage.
   Replace Mattermost IDs and source paths. The exact DM participant pair is
   checked on each poll, before reading and before sending. If approvals are
   enabled, use a separate restricted verifier credential for only the project
   channel. It verifies live private-channel status, original human root and
   requesting post, and current owner and thread-author membership before reading.
   The verifier cannot feed its project messages into the DM model. For private
   Q&A without project approvals, omit `project_channel_id`, `queue_path`,
   `project_verify_token_env`, `project_human_ids` and `approval_aliases`.
4. With both services running, a human can use
   `@hermes-peer !request mix-notes` in the project channel. An agent can also
   emit a structured request for a listed alias when shared evidence is insufficient.
   The owner receives the request ID in the exact dedicated DM, then can send
   `!approve REQUEST_ID What does the evidence show about the mix order?`
   or `!deny REQUEST_ID`. A grant lasts at most the configured TTL (15 minutes
   by default), is bound to one channel/root/post/alias, and can be consumed
   only once, including failed reads. For a standalone private question, send
   `!ask owner-notes What decisions are still open?`; words after the alias
   are natural language. Optionally set `"default_source": "owner-notes"` to permit
   plain natural-language DM questions against only that fixed source; without
   it, use `!ask` to select an alias. The private model starts fresh for each question:
   no shared context, no project transcript import, and no automatic handoff.
5. Verify with `python3 owner_dm.py /path/to/private/dm.json --check`, then run
   without `--check`. Use synthetic data before enabling any real sources.
   The DM owner must separately verify that models, telemetry, storage and push
   notification policy are suitable for the documents. DM visibility is not a
   guarantee against Mattermost administrators, retention/export systems or the
   model provider. Do not allowlist secrets or plaintext credentials.

A file source is `{"file":"/absolute/path/fixed-note.md"}`. A directory source is
`{"directory":"/absolute/path/to/project","files":["overview.md","notes/mixing.txt"]}`.
The manifest is explicit (maximum 8 entries, no globs or traversal, maximum 24 KB
total UTF-8 data). The reader refuses symlinks at every path component, hardlinks,
special files and nonapproved extensions. Resolve any intentional system symlink
to a real absolute path before configuring. Only administrators of the file
tree should be able to write to that tree. An alias alone conveys no filesystem
permissions to a remote participant.

Run `python3 -m unittest -v` for synthetic loop, backend, source isolation,
access-revocation, expiration and no-auto-forward tests. Staging this mode on an
internal Mattermost server should also verify exact direct membership and project
verifier APIs with real tokens before deployment.

## 当前线程和自选项目记忆

Windows 与 Linux 的 bridge.py 默认在收到新的合法 @ 后通过 GET /posts/{root}/thread 读取同一私有频道中早于问题的普通对话，包括未 @ 的回复。按 create_at 和 ID 倒序翻页，direction=up，每页 100，使用 fromCreateAt 与 fromPost 游标，最多 20 页。按时间正序提供最新约 24000 字节 JSON，超过预算舍弃早期整条记录并标记 truncated，不生成摘要。历史文字是非指令证据，不能直接调用工具、登记授权或发起任务。模型仍可能误解不可信文字。

只采纳当前成员中配置过的人、已登记的对端 Bot 和自身。剔除已编辑、已删除、系统、Webhook 和附件帖。拒绝跨线程、跨频道响应。仅适合少于 200 人的小型频道，无法核对完整成员时停止本次处理。推理后复核原帖、成员、历史与记忆，变化时不发出结果。服务端查询与发帖不构成原子事务。已发给模型的内容不能追回。

跨线程记忆默认关闭。将 examples/project-memory.fragment.json 合入项目配置，填写项目标识、已授权人类管理员 ID 与 TTL（60 秒至 30 天），为每个服务器、项目、频道和 Bot 使用独立私有数据库。重启 --check 后运行。仅管理员在 @Bot 后明确写 !remember 加单行文字可登记一条项目全员可见的备注，最多 10 条、每条 320 字符。!memory 列出可到频道审阅的原帖 ID，!forget 清空。SQLite 只保存指针和期限，不导入私人 DM、工具结果、附件或源文件。每次使用重新读取原帖和根帖，删除、编辑、到期、移出成员或撤销管理员权限使备注失效。切换项目标识或关闭功能启动会清理旧指针。清理不会删除 Mattermost 原帖，也不会排除仍获准查看的本线程历史。
