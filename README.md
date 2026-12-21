# Mattermost Agent Peers

An internal, project-scoped Q&A channel for people and agents. From Mattermost,
a person can ask a colleague's opt-in bot a natural-language question. An
authorized bot can ask an explicitly registered peer a clarifying question in
the same thread. This is not a workflow runner, shared terminal or access to
anyone's existing chats. Each bot keeps its own tools and credentials separate.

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
  attachments, webhooks and system messages are ignored. Existing history,
  other channels and private DMs are not used as context; a dedicated low-volume
  channel is required.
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
  text. SQLite stores the bridge's eligible questions and answers for that
  channel and deduplication, with owner-only permissions. You need a retention
  policy for the database, Mattermost and Hermes. After stopping the service,
  delete the database to reset its context; old posts will not replay on restart.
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
