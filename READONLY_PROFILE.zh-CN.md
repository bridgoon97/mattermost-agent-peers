# 受限只读工具与审核过的 Skill

## 选择能验证的能力

`unified.py` 的每条路由均可独立配置 `readonly_profile`。省略即关闭该配置。普通 `read_roots`、既有的主人执行服务和离线工具设置仍各自生效。只读配置与同路由的 `owner_harness`、`native_tools` 互斥，规划后端限独立的 Hermes 兼容无工具接口，启动和调用前检查 `/v1/toolsets`。本机 Pi 0.84.2 CLI 未找到 `--no-mcp` 实现，不能证明 CLI 规划进程的隔离，启用本配置的统一实例拒绝 Pi CLI 后端。独立 SDK 读取不受此限制。部署只读方案时移除旧执行入口。启动失败须检查配置和隔离条件，不能改为放行全部工具。

| 组件 | 本候选支持范围 |
|---|---|
| 桥接只读工具 | 授权目录内列出、查找、搜索、读取、续页。Windows 原生沿用 NT 句柄检查，Linux/WSL 沿用挂载点、目录身份和文件检查。 |
| 审核过的 Markdown | 向模型提供名称和说明，由模型按需选择正文。只传文本，绝不启动 Skill 所附脚本、安装器或链接。 |
| Pi SDK 原生 read、ls、find | 仅可选的 Linux x86-64 隔离子进程。使用真实 `createReadTool`、`createLsTool` 和 `createFindTool`，文件操作仅可见桥接交付的单份文本或一页已核验的相对名称，无权打开宿主资料目录。 |
| Hermes | 普通无工具 API 可搭配上述桥接能力。新配置不启动 Hermes 原生工具。旧版原生服务依赖外部 OS 隔离，详见 [NATIVE.md](NATIVE.md)。 |
| 记忆 | 各路由使用独立桥接状态。项目沿用原帖指针、受众和撤销复核。不会加载个人 Hermes memory、Pi 会话或 pi-memory。 |
| 扩展、MCP、原生 Skill 加载器 | 本配置不支持。未知选项拒绝，不能以自然语言启用。 |

## 首次配置

1. 先在测试目录创建合成资料。分别准备主人、项目和指定同事的目录，各自复制审核过的 [review.md](examples/readonly/review.md)。只给需要的路由复制。目录应为本地真实目录，不使用符号链接、junction、硬链接或共享写入的运行时目录。
2. 将 [主人片段](examples/readonly/owner.fragment.json) 或 [项目片段](examples/readonly/project.fragment.json) 中的字段合并到已有路由，保留 ID、名单和独立 runtime。修改目录路径。指定同事或 Bot 可在对应 `direct` 项中配置相同结构，使用其独有的目录、凭证和后端。没有全局继承。
3. `skills` 是名称到 `path`、`description`、`sha256` 的映射，最多 16 项。路径必须在本路由已授权的别名内，正文是至多 16 KiB 的 UTF-8 Markdown。手工检查内容后计算实际文件原始字节的 SHA-256。Windows 换行转换也会改变摘要。不要在运行时自动信任新摘要。
4. 按中文指南停机、检查配置并重新启动。先用合成提问测试「请按方案审查方法核对 docs/proposal.md」，确认其他路由没有该说明。模型可能不选择 Skill，选择与否由后端决定。直接使用显式文件命令时不会额外规划 Skill。
5. 撤销时停机，删除相应映射并重启。需要撤回文本访问权时也要移出授权根或撤销整个根。文件仍在 `read_roots` 内就可能作为普通文本被读到。删除映射不会删除已发出的回复。

PowerShell 计算已审核文件的摘要可用以下命令。

~~~powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath 'D:\REPLACE\TeamDocs\review.md').Hash.ToLowerInvariant()
~~~

Linux 或 WSL 可用 `sha256sum /REPLACE/TeamDocs/review.md`。WSL 采用 Linux 文件系统路径，不能直接填写 Windows 盘符。建议使用发行版内的私有目录，未验收宿主盘映射、网络共享和 WSL 互操作。

启用任一路由的只读配置后，统一入口检查各路由静态根、临时根、状态目录和 SDK 路径重叠。每个项目用独立的状态目录和已验证频道。禁止通过其他挂载、同步副本或额外资料来源绕过隔离。桥接无法验证远程模型服务内部的数据保留策略。须使用独立的可信内网后端。模型和 Mattermost 仍能收到当前授权范围内的数据。

## 可选 Pi SDK 工作进程

将 [SDK 片段](examples/readonly/pi-sdk.fragment.json) 的 `pi_sdk` 放入选定路由的 `readonly_profile` 内。SDK 必须是独立且可信的安装副本，路径指向包含 package.json、dist、node_modules 的包根。Node 必须是实际可执行文件。运行时和依赖须由管理员审核，禁止混入用户目录、凭证或可由其他用户修改的文件。检查入口版本和几个顶层路径权限不能证明整套供应链可信。

已合成验证的组合为 WSL Linux x86-64、Pi SDK 0.84.2、Node 24.18.0、bubblewrap 0.9.0、libseccomp.so.2 和 glibc。固定版本不匹配、启动自检失败或不支持命名空间时拒绝。Windows 原生不支持 `pi_sdk`，可只用桥接和文本 Skill。不要把旧版服务的 Pi 0.84.4 或 Hermes 0.21.0 版本检查当成本配置的兼容证明。

每次读取新建进程，仅挂载运行时、库和固定脚本。清空继承环境，使用独立命名空间、只读根、seccomp 套接字限制和 Node 权限模式。无宿主 HOME、用户资料根、模型凭证、脚本执行入口和持久会话。桥接先检查单个文件并通过管道发送文本，范围读取时工作进程可见该文件经检查的全文，最多 512 KiB；桥接只接受与授权范围一致的结果。正文搜索、宿主目录遍历、Skill 摘要校验仍由桥接处理。此工作进程没有模型连接，独立于负责决策的后端。进程超时或结果不一致时拒绝读取。

## 原生目录工具和 Skill 的调用限制

发 `!help` 查看本路由启用的原生工具和 Skill 名称。模型可以选择 `pi_ls` 按页查看当前目录，或选择 `pi_find` 在递归枚举的一页文件名中按区分大小写的字面子串匹配。桥接每页最多检查 64 项、选取 24 项，SDK 只处理这页清单。返回值逐项核对，不能添加、遗漏或替换名称。空页可能仍有后续，继续时验证原身份、会话、目录和授权范围。`pi_find` 使用 SDK 的自定义 glob 接口，不启动 fd。SDK 列表的顺序只适用于单页。

Pi 0.84.2 的 grep 实现会定位或尝试下载 rg，再生成子进程。不开放该执行路径。普通 `search` 仍可独立搜索已授权文本。要求调用未启用的原生操作或 SDK 返回未通过复核时，返回拒绝信息，不用普通工具伪造原生结果。模型可能误判用户意图，确认实际配置请使用 `!help`。目前未启用 Hermes 原生工具、Windows 子进程、原生记忆或执行型扩展。

可在单条已批准 Skill 的 `path`、`description`、`sha256` 同级增加 `"tools": ["read", "find"]`。可选值为 `read`、`list`、`find`、`search`、`next`、`pi_ls`、`pi_find`。这只收紧本轮加载 Skill 之后的文件调用。多条限制取交集；`[]` 禁止后续文件操作。无法启用路由没有的能力。显式限制会清除之前的分页游标。未配置时沿用路由权限。它不限制用户直接访问已授权根，也无法收回已经交给模型的内容。不要依靠 Skill 限制代替根目录授权。

## 复核与审计

项目工具沿用原请求、根帖、频道、身份和受众复核。仅临时取得调用权不能进入静态只读配置。临时目录保留原有独立授权检查，不继承静态 Skill 或 SDK。普通同事和 Bot 不能调用主人配置。工具结果不加入普通记忆，项目工具回复标记为 `source_result`。Skill 与文件均可能含诱导指令，模型仍可能选择授权范围内无关的资料，须以最小目录授权。已交付模型的内容无法追回。

各路由 SQLite 的 `readonly_audit` 只保留事件、作者、根帖 ID、时间、配置的引擎、涉及的唯一读取文件数和 Skill 数、处理状态。下次进入时清理，最多约 2,000 条或 30 天。计数不含目录枚举和搜索扫描。`finished` 表示浏览流程结束，可能是跳过或拒绝。投递确认看 `delivery_receipts`。不会记录提示、正文、路径或密钥。

运行 `python3 -B -m unittest test_readonly_profile -v` 做合成回归。另行提供经过审核的临时 SDK 副本和 Node 绝对路径，通过环境变量 `PILOT_TEST_PI_SDK`、`PILOT_TEST_NODE` 启用三个真实运行时测试。不会自动安装依赖、连接真实模型或联系 Mattermost。

参考 [Pi SDK](https://docs.pi.dev/latest/sdk)、[Pi Skills](https://docs.pi.dev/latest/skills)、[Pi Extensions](https://docs.pi.dev/latest/extensions)、[Hermes 工具集](https://github.com/NousResearch/hermes-agent/blob/main/tools/toolsets.py)、[Skills](https://github.com/NousResearch/hermes-agent/blob/main/tools/skills_tool.py)、[memory](https://github.com/NousResearch/hermes-agent/blob/main/tools/memory_tool.py)。上游主分支会变化，实际运行以本地版本和自检为准。
