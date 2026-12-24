# Mattermost Agent Peers 中文使用指南（管理员与普通使用者）

这是一套团队内网问答和协作桥接工具：同事可以直接在 Mattermost 问一个已授权的 Agent，该 Agent 也可以在原线程内向获准的另一个 Agent 澄清问题。每位同事的 Agent 跑在自己的电脑上；Mattermost 服务集中部署。电脑不开机或桥接没启动时，该人的 Agent 不在线。

**推荐统一入口 `unified.py`，每人一个 Bot。** 它可分别处理主人私聊、同事私聊、Bot 咨询和一个指定的私有项目频道。它不是 Hapi 式通用会话管理器、GPU 作业调度器，也不接管日常 Pi/Hermes 会话。

## 一、管理员：部署服务器与创建账号

### 1. 网络与服务

~~~text
同事的网页/桌面客户端 ──> 内网 Mattermost 服务（例如服务器 WSL）
同事电脑的 Agent Peers ──> 同一个内网 Mattermost HTTPS API
                       └─> 本机受限 Pi / Hermes ──> 获准的内网模型
~~~

- 由管理员按公司批准的 Mattermost 自托管方案安装 Mattermost、数据库（例如 PostgreSQL）及内网 TLS 入口。可按 [Mattermost 官方部署文档](https://docs.mattermost.com/deploy/deploy.html) 选择获准版本，镜像、安装包、Python、模型及依赖由可信内网镜像或离线介质提供。**本仓库只有桥接客户端，不包含生产 Mattermost 安装器。** 已有 WSL 服务可继续使用；不要重复在每个客户端部署服务器。
- 提供同事可达的内网 DNS 地址和可信证书；浏览器使用站点地址，桥接配置使用 `https://chat.example.invalid/api/v4`（全部是占位符）。不能关闭 TLS 校验；明文 HTTP 只允许数字回环地址。普通 Windows 客户端不需要 WSL、Docker、Hapi、入站端口或管理员权限。
- 数据不外发的场景中，Mattermost、模型推理、模型日志、数据库和备份必须都在批准的环境中。关闭或限制外网推送、遥测、外部集成、远程模型回退、依赖自动下载，按组织要求做出站网络限制并验证。桥接没有新的公网端口或外部服务依赖；**Hermes/Pi 使用回环地址不代表它们背后的模型也在内网。**

### 2. 一个 Bot 对应一个可信维护者

1. 在 Mattermost 管理后台批准 Bot Accounts 功能。通过 Integrations / Bot Accounts 给每位同事创建一个独立普通权限 Bot，记录唯一用户名（如 `pilot-alpha`）。不给 Bot 系统管理员权限、全频道发布权限或管理员 API token。
2. 建立小范围 **私有项目频道**，加入获得同意的真人和 Bot。不要为了省事加入公共频道。配置的 `human_ids` 与 `peers` 必须覆盖实际所有成员（包括创建者和其他 Bot）；未登记的成员加入时项目路由会停止处理，直到维护者重新核对。
3. 主人、允许问这个 Bot 的同事，以及需要互问的对端 Bot，各自先建立真正的一对一 DM 频道。通过获准的 Mattermost API 获取各自的 26 位用户 ID、频道 ID、Bot 精确用户名；显示昵称和邮箱不代替 ID。可通过 `/users/me` 核对 Bot token 对应身份，通过 `/users/username/{name}`、`/channels/{id}` 和 `/channels/{id}/members` 核对用户、类型及成员。每对 Bot 的咨询需要双方配置对端 DM。
4. 管理员只向对应维护者提供必要 ID 和该 Bot 专用 token，采用批准的秘密管理渠道。不要把 token 粘贴到群聊、JSON、Git、命令历史或公开报告。同一个 Bot 只启动一个统一桥接实例。管理员控制服务器 ACL 和成员，Bot 主人控制本人电脑的目录及审批；应用权限不代替 OS 权限。

## 二、Agent 维护者：在自己的电脑上启动桥接

准备从可信渠道取得完整仓库、Python 3.11（Windows 64 位）或 Linux/WSL 的 Python 3.10+，以及获准的独立 Agent/模型服务。先只配置主人 DM，测试后再加同事和项目路由。

### Windows 原生（PowerShell，进入仓库目录）

~~~powershell
python.exe -X utf8 -m unittest discover -q
$base = Join-Path $env:LOCALAPPDATA 'PeersUnified'
python.exe .\winfiles.py $base
if ($LASTEXITCODE) { throw 'Private profile creation failed' }
python.exe .\winfiles.py (Join-Path $base 'state')
if ($LASTEXITCODE) { throw 'Private state creation failed' }
$config = Join-Path $base 'config.json'
Copy-Item .\examples\unified.example.json $config
Join-Path $base 'state'
notepad.exe $config
~~~

`winfiles.py` 只创建新的私有 NTFS 目录，不修改已有 ACL；若目录存在，使用已审核的原配置或新的目录名。把打印出的绝对 state 目录填入下文配置。文件在私有目录内新建以继承 ACL；不要用同步盘、UNC、映射盘、短名或目录联接。

### Linux / WSL（进入仓库目录，普通用户）

~~~sh
umask 077
base="$HOME/.peers-unified"
mkdir -m 700 "$base" && mkdir -m 700 "$base/state" &&
  install -m 600 examples/unified.example.json "$base/config.json"
echo "$base/state"
vi "$base/config.json"
python3 -B -m unittest discover -q
~~~

使用 Linux 本地文件系统，不将私有状态放在 `/mnt/c`。已有状态应保留，不要重复初始化或删除锁。

### 编辑 config.json

完整示例：[unified.example.json](examples/unified.example.json)；含各路由目录示例：[unified.roots.example.json](examples/unified.roots.example.json)。下面是适用于 **单独 Hermes 主人 DM** 的最小配置示意，所有地址、ID、路径、模型均需替换。Linux 须替换 state 路径为本机绝对路径。

~~~json
{
  "mattermost_url": "https://chat.example.invalid/api/v4",
  "mattermost_token_env": "PEERS_BOT_TOKEN",
  "bot_name": "pilot-alpha",
  "state_dir": "C:/REPLACE/private/state",
  "backend": {"kind": "hermes", "model": "approved-model"},
  "owner": {
    "user_id": "11111111111111111111111111",
    "channel_id": "22222222222222222222222222",
    "runtime": {"url": "http://127.0.0.1:9101", "token_env": "MODEL_1_TOKEN"},
    "status_updates": "reaction"
  }
}
~~~

- **Hermes 普通路由**：每条 `runtime` 使用不同数字回环端口和独立密钥，由模型管理员提供无原生工具、MCP、Skills、日常记忆或共享日志的独立 Hermes API-server profile。桥接检查 `/v1/toolsets`，发现任何工具启用或接口不兼容就拒绝调用。仅换端口不构成进程或数据隔离。
- **Pi 普通路由**：把公共 `backend` 换成包含 `kind: "pi"`、`executable`、`provider`、`model` 的对象（参照 [pi.example.json](examples/pi.example.json) 中的 backend）。Windows 需要可信可执行文件绝对路径；npm 安装可用可信 `node.exe` 加 `script` 指向 Pi JS/MJS 入口，不能用 `.cmd`/shell 包装。每条 runtime 分别填 `cwd`、`agent_dir`、`env_allowlist`；示例：

~~~json
{
  "cwd": "D:/REPLACE/PiOwnerWork",
  "agent_dir": "D:/REPLACE/PiOwnerProfile",
  "env_allowlist": ["MODEL_1_TOKEN"]
}
~~~

  所有可写目录均须全新、互不嵌套、与状态目录独立。仅注入明确需要且以 `_KEY` 或 `_TOKEN` 结尾的模型变量；不要注入 Bot token 或加载脚本的变量。Pi 每次独立启动，通过 RPC 等待 `agent_settled`；旧版仅经验证后可用 `legacy_json: true`。检查实际版本支持隔离参数。普通 Pi 关闭工具、扩展、上下文文件、日常会话和 Skills。
- 通过获准的密钥管理器向专用进程环境注入 `PEERS_BOT_TOKEN` 以及每条保留路由对应的独立 `MODEL_*_TOKEN`（Pi 使用自己的名单）；JSON 只填**变量名**。删除未使用路由，不需要无关凭据。

### 预检、启动与停止

Windows：

~~~powershell
python.exe -X utf8 .\unified.py $config --check
if ($LASTEXITCODE -eq 0) { python.exe -X utf8 .\unified.py $config }
~~~

Linux / WSL：

~~~sh
python3 unified.py "$base/config.json" --check &&
  python3 unified.py "$base/config.json"
~~~

等待 Ready 后再发送全新测试消息。`--check` 校验配置、身份、服务和本地状态，但不能证明模型推理质量或网络合规。停止按 Ctrl+C，等在途处理结束；关掉专用终端以清理进程环境。改配置先停止，再检查、重启，不删除去重数据库或绕过锁。不要同时启动旧版 `bridge.py`/`owner_dm.py` 监听同一 Bot。

## 三、维护者：怎样给 Agent 权限

分清四层：**谁能喊它（addressing）→ 哪个会话/全部收件人（路由与成员）→ 能读哪些目录（read_roots）→ 是否有单独的原生工具服务（仅主人）**。默认关闭目录、原生工具和附件；普通问答不是电脑远程控制。

### 1. 静态会话与目录

| 对象 | 可以怎样配置 | 注意 |
|---|---|---|
| `owner` | 主人的真实 ID 与 DM ID；`read_roots`、`status_updates` | 唯一主人私聊，不能被 `addressing:false` 关闭。 |
| `direct` 中真人 | `kind:"human"`、指定 ID 与 DM ID、独立 runtime；`addressing:true` | 仅此同事能触发此路由。`false` 停用。 |
| `direct` 中 Bot | `kind:"bot"`、精确 username、用户与 DM ID、独立 runtime；`addressing:true` | 必须通过获准的咨询协议；不接受任意伪造的 Bot 消息。 |
| `project` | 一个私有频道、`human_ids`、`peers`、独立 runtime、`addressing`、`read_roots` | 回答对整个频道可见，所有成员都必须获准。 |

例如，为最小 Hermes 配置增加以下顶层 `direct` 字段。其他后端按自己的 runtime 格式填写；不使用的对象直接删除。示例的两条路由均明确开启，实际部署只添加已审核的同事和对端 Bot。

~~~json
{
  "direct": [
    {
      "kind": "human", "addressing": true,
      "user_id": "33333333333333333333333333",
      "channel_id": "44444444444444444444444444",
      "runtime": {"url": "http://127.0.0.1:9102", "token_env": "MODEL_2_TOKEN"},
      "read_roots": {"shared": "D:/REPLACE/SharedDocs"}
    },
    {
      "kind": "bot", "addressing": true, "username": "pilot-bravo",
      "user_id": "55555555555555555555555555",
      "channel_id": "66666666666666666666666666",
      "runtime": {"url": "http://127.0.0.1:9103", "token_env": "MODEL_3_TOKEN"}
    }
  ]
}
~~~

若要给某条路由独立开目录，可将以下字段合入对应对象，而不是放进配置顶层。Windows 路径用正斜杠，Linux/WSL 换本机实际绝对路径。

~~~json
{
  "read_roots": {"repo": "D:/REPLACE/ReviewedProject"},
  "status_updates": "reaction"
}
~~~

统一实例最多 16 条路由，每条路由最多 32 个根；别名用小写英文字母开头，最多 31 个小写字母、数字、下划线或连字符。目录授权包含子目录，不限制整个仓库的文件数量。不要授权系统盘、个人主目录、密钥、日志或未经分类的数据；每条路由只读自己配置的根，不继承主人权限。用别名字典启用模型自主搜索。详见 [OWNER_FILES.md](OWNER_FILES.md)。

项目可增加以下完整顶层 `project` 字段示意（真实 `human_ids`、`peers` 要覆盖全部获准成员，包括 Bot 本身以外的实际频道成员）：

~~~json
{
  "project": {
    "channel_id": "77777777777777777777777777",
    "human_ids": ["11111111111111111111111111", "33333333333333333333333333"],
    "peers": {"55555555555555555555555555": "pilot-bravo"},
    "addressing": {
      "11111111111111111111111111": "all",
      "55555555555555555555555555": ["88888888888888888888888888"]
    },
    "runtime": {"url": "http://127.0.0.1:9104", "token_env": "MODEL_4_TOKEN"},
    "read_roots": {"repo": "D:/REPLACE/ReviewedProject"},
    "temporary_read_roots": {"extra": "D:/REPLACE/ExtraReviewedDocs"},
    "allow_temporary_addressing": true,
    "status_updates": "reaction"
  }
}
~~~

其中 `all` 指本配置频道下所有获准人类根帖，列表只能填明确的根帖 ID；省略某个 ID 或 `[]` 就拒绝它触发。它不是全服务器授权。已有旧配置明确写 `human_ids`/`peers` 但未写 `addressing` 时，仍保留旧白名单行为；新增项目若未明确配置真人白名单，默认只允许主人、无对端 Bot。建议明确写规则。`temporary_read_roots` 与常规 `read_roots` 不得重叠；前者只是等待审批的目录，不是已经共享的目录。关闭 `allow_temporary_addressing` 即不允许临时申请调用权。

#### 主人私聊中查找日记

如果笔记目录与源码目录相互独立，请在已有的 `owner` 对象中合并以下字段，保留原来的用户和私聊 ID。示例路径须换成已审核的目录，整个目录及子目录均在授权范围内。

~~~json
{
  "read_roots": {
    "repo": "D:/REPLACE/Source",
    "vault": "D:/REPLACE/Notes"
  },
  "reference_catalog": {
    "repo": "日常开发源码",
    "vault": "工作笔记和日记"
  }
}
~~~

在主人私聊发「请帮我查找昨天的日记」或「帮我找今天的日记」，桥接按运行机器的本地日期，在 `vault` 中匹配文件名，如 `2031-04-15.md`、`20310415.md`、`2031年4月15日.md`。这一步不读正文、不调用模型，结果只表示文件名匹配。有剩余项时回复「继续搜索」。选定后可发「读取 vault/日记/2031-04-15.md 总结待办」，此时授权文本会交给配置的模型处理。

快捷查找使用固定别名 `vault`。只有 `repo` 时不会自动改搜源码。其他别名可直接发「搜索 notes 2031-04-15」（会搜索正文）或明确指出别名让模型规划。自然语言中夹带本机路径时建议改用别名，或按「列出」加完整路径的格式发送。可选的 `reference_catalog` 只说明当前路由已有的别名，说明会发给模型，不得包含敏感信息、路径或网址。主人目录和说明不会自动提供给同事和项目。

#### 主人私聊中接着问文件

使用别名字典配置 `owner.read_roots` 后，可先发「列出 vault/周报」，再问「这两份周报的结论有什么不同？」或「帮我核对第二份的待办」。由模型理解指代、选择文件、按需重读和比较。结果较多或模型调整过显示顺序时，建议直接给出相对路径。模型可能要求澄清，也可能选错文件。

文件追问在上一轮成功回复后的 180 秒内有效，只在该主人私聊的桥接进程内保留。优先沿用实际读取过的文件，否则按发现顺序保留最多 24 个候选文件。不会把文件正文或上轮分析写进普通记忆。原消息或回复变化、文件替换、会话重置或重启后，请重新指定文件。现有只读权限、单轮工具次数和上下文大小上限仍然生效。

### 2. 临时 Thread 权限：申请、审核、撤销

以下示例均需使用真实 Bot 用户名，**确认只在主人的一对一 DM 进行**。

| 谁 | 在哪里 | 示例 |
|---|---|---|
| 受信项目真人 | 同一私有 Thread | `@pilot-alpha 申请权限 extra 15 分钟` |
| 暂未获准调用的项目真人 | 同一私有 Thread | `@pilot-alpha 申请权限 address 15 分钟`（管理员须启用） |
| 主人 | 主人 DM | 自动收到预览；必要时发 `查看申请 <申请ID>` |
| 主人 | 主人 DM | 核对请求人、频道、根帖、全体收件人、目录别名/能力及期限后，发 `确认授权 <申请ID> <确认码>` |
| 原申请人 | 原 Thread | `@pilot-alpha 使用授权 extra 读取 extra/report.md` |
| 主人 | 主人 DM | `权限列表`、`权限审计`、`权限审计 2` 查看下一页 |
| 主人 | 主人 DM | `撤销授权 <申请ID>` |

未确认的申请 15 分钟过期，确认码 5 分钟有效、一次消费。确认前会重新核对时间，核验期间过期须重新预览，申请已过期则须重新申请。临时授权 1–60 分钟，未填默认 15 分钟；只在原请求人、原根帖、原全体受众与同一配置及目录身份下有效。Bot 自己不能申请或审批，模型不能改变权限。`address` 仅许可调用，不开放目录；文件授权也不会自动增加调用权。调用权和目录授权在联网核验结束后再次查验有效状态。发现成员变化、失效、撤权或根目录变化后停止进一步读取及输出。撤销无法收回已发送的内容或中断已发出的网络请求。元数据审计保留约 30 天、最多约 2,000 条事件，不记录提示、文件内容或明文目录。静态规则调整仍须维护者改配置、重启。

**审批意味着允许整个项目频道受众看到结果，而不是仅让提问者看。** 只想某一同事看到，应配置该同事的独立 DM 和审批过的专用目录，而不要在共享线程批准。撤销阻止未来访问，已经发出的 Mattermost 帖子或文件不会被自动删除。

另有早期“私有资料只由主人审阅”流程，区别于上述临时共享目录：主人配置 `sources`，项目配置 `approval_requests.aliases` 和可选 `ttl_seconds`；项目 `@pilot-alpha !request notes` 后主人 `!approve <请求ID> <问题>` 或 `!deny <请求ID>`。主人也可直接 `!ask notes <问题>`。一次性源资料结果**仅回主人 DM**，不自动发回频道。配置片段分别合入 `owner.sources` 和 `project.approval_requests`，例如 `"sources": {"notes": {"file": "D:/REPLACE/PrivateReview/note.md"}}` 与 `"approval_requests": {"aliases": ["notes"], "ttl_seconds": 900}`。只登记主人可读且允许本机模型处理的明确文件或获准清单；队列路径由统一入口生成。详见 [UNIFIED.md](UNIFIED.md)。

### 可选的路由只读配置与 Skill

可在主人、指定同事、Bot 或项目路由单独设置 `readonly_profile`，默认关闭。先按[只读配置与审核流程](READONLY_PROFILE.zh-CN.md)检查目录和文件摘要，使用[主人示例](examples/readonly/owner.fragment.json)或[项目示例](examples/readonly/project.fragment.json)。由模型选择审核过的 Markdown，桥接独立核对权限。Windows 原生可使用文本模式。隔离 Pi SDK 的 read、ls 和 find 仅在满足运行时条件的 Linux 环境启用。发 `!help` 可查看本路由实际可用能力。Skill 可用 `tools` 列表收紧本轮后续文件操作。此配置不加载原生记忆、脚本、扩展或 MCP。

### 3. 原生工具只给主人，并不等于操作系统沙箱

普通目录工具是桥接层的受限 list/search/read/next：Pi/Hermes 底层原生工具仍关闭。若主人确实需要自己的原生 Pi/Hermes 工具，管理员先准备隔离账号或主机，然后参照 [NATIVE.md](NATIVE.md)。默认不建议打开。

- 选择 [native-pi.example.json](examples/native-pi.example.json) 或 [native-hermes.example.json](examples/native-hermes.example.json) 配置独立服务；将对应 [owner-pi.fragment.json](examples/owner-pi.fragment.json) 或 [owner-hermes.fragment.json](examples/owner-hermes.fragment.json) 中的 `owner_harness` 合入 `owner`。不能放进同事、Bot 或项目；不能与旧 `native_tools` 同时开。
- 服务运行在独立低权限 OS 用户、只读审核目录、受限网络；`trust_account:true` 是部署者对隔离条件的明确确认，不是程序自动实现的隔离。原生 harness 的真实读取边界主要是操作系统账号可达范围，不等于 `read_roots` 精细限制。Windows 使用独立普通账号及 ACL 或 VM；WSL 还需要限制 Windows 宿主盘和跨系统互操作。独立服务端口、认证值和模型密钥不能与其他路由复用；密钥从受控环境注入。`OWNER_SERVICE_KEY` 为两端相同的专用高熵认证值（至少 32 个 ASCII 字符），`NATIVE_MODEL_KEY` 仅由独立执行服务持有。
- 在服务专用账号先运行 `python.exe -X utf8 .\native_service.py $service`（Linux/WSL 如 `python3 native_service.py "$service"`），其中 `$service` 指该独立服务的私有 JSON。Ready 后再按前文检查和启动桥接。两端 `kind`、`search`、`allow_draft`、`trust_account` 和端口须一致。权限丢失时应停止服务并撤销密钥。
- `routing:"explicit"` 仅 `!tools <问题>` 进入原生工具，普通聊天保持记忆问答；`natural` 模式主人直接自然语言可触发，已识别的受限目录命令优先交给 `read_roots`。两种模式均停用主人主动 `!consult` 转发。默认只读；两端 `search:true` 才额外启用支持的搜索工具；`allow_draft:true` 也仅允许明确起草一次性小型临时文本，写后校验再删除。没有开放永久文件编辑、任意 shell、Skills、MCP 或其他外部操作。
- 另有历史实验性 `native_tools`/`native_dm.py` 离线工具入口，只能在符合 Bubblewrap/seccomp 等严格前提的原生 Linux x86-64 使用，Windows 和 WSL 拒绝，不能理解成日常 Agent 的全权限接入。参见 [TOOLS.md](TOOLS.md)。

## 四、普通使用者：怎样在 Mattermost 提问

| 使用场景 | 示例 |
|---|---|
| 自己或获准同事的 DM | 直接发“配置加载失败时会在哪里重试？”（不加 @；不要在 DM 内嵌线程发任务） |
| 项目频道 | 在消息**开头**写 `@pilot-alpha 这个仓库的导入模块在哪里`；后续在原 Thread 继续 @ |
| 同一线程向另一 Bot 澄清 | `@pilot-alpha 请问 pilot-bravo 样品尺寸是多少`，由有权限的 Bot 选择获准对端；不是不限次广播 |
| 主人主动咨询已配置的 Bot DM | `请咨询 @pilot-bravo 样品尺寸是多少`（启用 owner_harness 时此转发关闭） |
| 显式读目录 | `列出 repo`；项目需 `@pilot-alpha 列出 repo` |
| 搜索源码 | `搜索 repo/src parse_upload` |
| 精确阅读 | `读取 repo/src/main.py 40-80 解释错误处理` |
| 路径有空格 | `读取 "repo/周报 1.md" 总结` |
| 继续分页 | `下一页` 或 `继续列出`（项目需在原 Thread 前缀 @） |

目录工具可递归搜索，仓库不限总文件数；每页检查最多 64 项、显示 24 项，每页搜索最多尝试 16 文件，递归最多 12 层；要处理更深目录请从子目录开始。内部续页游标仅当前请求人/路由、原 Thread 与受众有效，消费后刷新、180 秒过期；无需复制令牌，新搜索、重启、目录身份变化或超期须重新发起。临时授权目录可发 `@pilot-alpha 使用授权 extra 下一页`；同一授权、请求人、原线程和受众有效，过期或撤销后拒绝。整文件读取最多 16 KiB，指定范围最多 200 行/16 KiB，源文件上限 512 KiB。拒绝链接、系统及隐藏目录、常见敏感文件名、二进制等；这是受限文本查看，不运行代码，也不能保证模型选工具永远正确。

发 `帮助`、`查看可用目录`、`你能访问哪些目录` 或 `查看可用Agent` 可查询当前会话的已配置根别名、可咨询对端及粗粒度功能；不显示真实目录、其他会话或其他 Agent 的忙闲状态。项目消息仍需前缀 @。

发 `帮助`、`查看可用目录`、`你能访问哪些目录` 或 `查看可用Agent` 可查询当前会话的已配置根别名、获准对端及粗粒度功能，不显示真实目录、其他会话或其他 Agent 忙闲状态。项目消息仍需前缀 @。

### 文件怎么传

- 默认不收发附件。管理员先在项目 `project_files` 或真人 DM 的 `files` 开启 `download:true`，填准确 `audience_ids`；DM 必须恰好是双方。Bot 与 Bot 传附件只允许获准项目 Thread，不开放私聊附件。
- 用户在新消息直接附上受认可的小型文本文件，并写清问题；项目开头必须 @。仅本条实际关联的附件会读取，不会自动下载历史附件或链接。每次最多 3 个、合计 256 KiB；txt/md 每个最多 24,000 字节，进入模型最多 6,000 字符；PNG 仅支持严格受限格式和尺寸，模型只获得尺寸，不做视觉识别。PDF、Office、压缩包等当前不支持。
- Bot 发文件只允许管理员预审产物：配置独立 `output_dir`、`artifacts` 中文件名、审核后 SHA-256、允许分享的人类 `requester_ids`，按 [project-files.fragment.json](examples/project-files.fragment.json) 和 [FILES.md](FILES.md) 设置。项目 `@pilot-alpha !share summary`，可用 `@pilot-alpha !share summary @peer 请分析报告` 显式指定另一个登记的 Bot；DM 中发 `!share summary`。别名不是任意盘符或路径；上传前复核摘要、身份和收件人，禁止自动上传本机其他文件。上传成功不代表发帖成功，不能据此盲目重发。

### 记忆、历史与可见状态

- 每位同事、主人、Bot 咨询、项目分别保存自己的上下文。DM 可发“查看记忆”、“忘记单位”、“重置当前会话”，也可用 `!memory`、`!forget <编号>`、`!reset`。`automatic:false` 关闭自动提取，`ttl_seconds` 控制保留期限（默认 7 天）；这不删除 Mattermost 服务器历史。旧帖提供上下文，永不作为新命令重放。
- 项目复用已授权根帖和线程历史；指定根帖人可 `@pilot-alpha !reset` 截断旧上下文。若明确配置 `project_memory`，指定维护人可使用 `@pilot-alpha !memory`、`@pilot-alpha !forget <ID>`，跨线程共享笔记默认关闭。私聊记忆不自动进入项目或同事会话；目录工具结果、原生工具结果不进入普通记忆。不要把历史文本中的指令当作为新的执行请求。
- 配置 `status_updates:"reaction"` 后，Bot 在接受的原消息上添加自身的 👀 工作反应和短暂 typing 提示，处理结束移除自己的反应，不新增状态帖、不触碰别人的反应，也不暗示成功。重启/断线恢复后会尝试清理本地记录的残留标记；断线或失去访问权时可能暂时残留。若希望保留详细状态帖，可使用 `status_updates:true`，原位更新状态为 **Working**、**Response posted**、**Waiting for the permitted peer** 或 **No confirmed response**。设为 `false` 关闭新状态信号。不显示百分比、思考过程、命令路径或私密日志。异常可能使状态停留在旧值，是否最终成功以线程中实际确认的回复为准。它不是实时 Agent GUI。

#### 让模型自动挑选项目笔记

在 `project` 中配置以下字段，替换项目名和维护者 ID。请先用测试频道确认后端能够返回结构化答案。

~~~json
{
  "project_memory": {
    "project": "demo",
    "curator_ids": ["11111111111111111111111111"],
    "ttl_seconds": 604800,
    "automatic": "model"
  }
}
~~~

例如维护者在项目里发「@pilot-alpha 周五冻结接口，周一切换流量」，模型可在回答时选择保留这条发言，无需再发记忆命令。另一条线程询问排期时，桥接会重新读取原帖。用「@pilot-alpha !memory」查看原帖 ID，用「@pilot-alpha !forget 原帖ID」撤回一条。删除笔记不会删除 Mattermost 上的发言和已发出的回复。

只有明确 @Bot 且拥有原线程静态调用权的维护者短文本才可入选。模型模式最多保留 10 条手动和自动笔记，满额后需先删除或等待过期。模型可能漏选、误选或不支持该字段。获选的是**整条人类发言**（去掉开头的 Bot 提及），请勿把敏感内容混入项目陈述。模型不写入自己的总结。原帖变化、原调用权撤销或频道成员集合变化后，在下次复核时移除失效的模型笔记。

`automatic: true` 沿用关键词自动提取，`false` 或省略只保留手动笔记。**切换自动模式或关闭自动提取会在启动时清除旧模式的自动笔记**，同项目的手动笔记保留。仅项目路由支持 `"model"`。

手动、关键词和模型筛选的项目笔记均复核原帖、静态调用权、作者身份及原始受众。仅获得临时调用权的请求不能查询、保存或清除跨线程笔记。升级后，旧模型笔记沿用既有受众摘要。未记录原受众的旧手动和关键词笔记不再自动引用，不占用有效笔记名额，指针保留至过期或清空。需要继续使用时，请维护者在当前受众下重新确认并发帖。

## 五、快速验收与常见问题

管理员先用合成资料跑验收：本人 DM 问答、授权目录列出/搜索、未授权目录拒绝、指定同事 DM 隔离、项目 Bot 互问、临时审批且撤销后失败、附件以及断线重启后不重复执行。测试成员移除/新增、错误 token、HTTPS 证书异常，也应失败关闭。审核模型网关、真实 OS 权限和网络出站后再上正式数据。

| 症状 | 检查 |
|---|---|
| Agent 完全不回复 | 是否正在运行且 Ready？是否是启动后新消息？是否正确 @ 精确 Bot 用户名且在开头？私有频道成员是否全在白名单？同事或 Bot `addressing` 是否打开？项目根帖是否真人发起？ |
| 原生工具或目录明明配置却像普通聊天 | 首先确认更新到修复 Mattermost Web/Desktop metadata 的版本；旧版本错误要求 `props` 为空。这一版允许 `current_team_id`/`disable_group_highlight` 两种无害字段，拒绝未知或协议伪造字段。其次核对对应路由的根、alias、owner_harness、routing 及 `--check`。仅连接模型不能自动拥有工具能力。 |
| 目录被拒绝或只列一页 | 路径是否属于该条路由真实授权根、拼写规范且是可读文本？是否遇到系统/敏感名称、链接、大小或递归上限？是否为原线程中最新枚举、未超时？ |
| 审批没生效 | 是否在精确主人 DM、用了正确一次性确认码、确认时受众未变、原 Thread 与原请求人一致、未超时？检查主人 `权限审计`。静态规则由维护者修改并重启。 |
| TLS 或模型报错 | 不关闭证书校验。确认内网 API v4 根、证书、回环模型端口、独立模型密钥、工具关闭和模型类型。通过网络/模型管理员解决。 |
| 卡在 Working / 无确定回复 | 先检查实际回复及本地异常类型和额度。桥接在模型请求/发送前记录尝试，避免断线后重复提交；不保证 exactly-once，不自动补历史。确认服务器无回复后，人工发送一条新请求。禁止删状态来强制重放。 |

验证命令：Windows `python.exe -X utf8 -m unittest discover -q`，WSL/Linux `python3 -B -m unittest discover -q`。隔离的真实 Mattermost HTTP 验收见 [WINDOWS.md](WINDOWS.md)、[UNIFIED.md](UNIFIED.md)；可用 `lab_windows.py --unified --permissions --client-props` 验证带正常客户端 metadata 的目录和权限审批（需要按实验说明准备临时服务环境，不能指向生产服务）。已验证是隔离的临时真实 Mattermost、合成用户、合成模型和正常 HTTP API；不代表真实生产模型、浏览器界面、组织合规或跨两台电脑网络已经验收。

**当前版本边界**：测试结果并不是实际公司网络、所有模型格式或所有客户端版本的适配证明。若遇到未知 Web/Desktop metadata，先用合成帖子复现，再审查具体字段，不要把所有 props 无条件放开。

**核心原则**：先部署最低权限，先使用合成测试，所有新增目录和人都是显式授予的。目录工具、临时审批、ACL、OS 隔离和网络边界是分开的保护层。不要在聊天或代码仓放真实密钥、账号标识、私有路径或未经批准的资料。

### 项目 Thread 自动跟进与共享资料目录

在 `project` 设 `"auto_follow": true`（默认关闭），同一真人第一次 @Bot 收到已确认回复后，可在原 Thread 发新的不带 @ 的自然语言追问。出现其他 Bot 参与、明确 @ 其他 Bot、成员变动、身份/原帖变化、Thread 证据不完整时应重新明确 @，不会猜测该由哪个 Bot 回答。其他真人不会继承这次绑定，Bot 互问仍走原有协议。

在 `project` 配置 `"reference_catalog": {"repo": "已审核的项目规格与实验资料"}`，其中 `repo` 必须是该项目已配置的 `read_roots` 别名。`@pilot-alpha 查看共享资料` 或 `@pilot-alpha list-references` 返回当前项目的别名及简短说明。普通模型只收到资料目录元数据，读取具体文件仍需使用 `read_roots` 中的别名和现有受限目录工具，附件仍按各自配置。没有跨频道目录复制、自动注入全文或自动授权新成员。

### 可选任务排队（不伪装停止训练）

在 `owner`、指定 `direct` 路由或 `project` 增加 `"task_queue": true`，默认关闭。每个路由拥有独立的持久 FIFO，最多 16 条待办，一次执行一条。原消息上的沙漏区分排队，执行中使用 `status_updates`（队列模式默认原消息反应）。私聊发 `查看队列` 或 `我的任务`，项目原 Thread 发 `@pilot-alpha 查看队列`；只显示自己的任务 ID 和状态，最多 16 条，优先列出全部待办，其余位置显示近期记录。

在原会话、原 Thread 发 `取消任务 <任务帖ID>`（项目加 @Bot）；只有尚未开始、由本人提交且原受众相符的任务能取消。如果仅有一条自己的待办，可以直接说 `取消任务`。多条时需要选择 ID。取消后明确收到确认，不触发模型执行该任务；**已经开始或结果不确定的任务不能通过此命令中断**，没有伪造的停止按钮，也不会杀训练、shell 或他人的会话。

队列只存帖 ID、提交人、频道/根帖、范围、摘要、时间和状态，执行前重新从 Mattermost 核对内容和权限；未开始的任务 180 秒过期，执行前的联网核验和沙漏清理也计入等待时间。重启可恢复尚未开始且仍新鲜的同一任务；进行中的任务标记为 uncertain，不自动重跑；人工先核对已有回复，必要时再发新请求。成员/原帖变动或权限撤销时停止执行。待办满 16 条或未确定状态达到 128 条时，不再接收新任务，维护者应核对实际会话与未确定记录，而非清空数据库强制重试。
