# Windows 原生客户端试运行

[Optional owner-only native Hermes and Pi tools](NATIVE.md)

[Scoped repository tools for owner, direct and project / read_roots](OWNER_FILES.md)

[One Bot, isolated sessions and automatic memory / unified.py](UNIFIED.md)

The separate Bot setup below applies to the legacy two-process deployment.

[项目附件收发与授权](FILES.md)

[工具权限、共享检索与独立离线 DM](TOOLS.md)

每位同事使用自己的普通 Windows 账户。服务仍在 WSL。客户端只发起出站请求，不需要 WSL、Hapi、管理员权限、入站端口或第三方 Python 包。先用合成资料完成下列测试。不要复制日常 Agent 目录、聊天、个人密钥或整盘资料。

## 1. 无凭证自测

从团队认可的渠道取得这一版完整代码，解压到本机固定 NTFS 盘的个人目录。在该目录打开 Windows PowerShell。使用用户级安装的 64 位 CPython 3.11，若未加入 PATH，手动将 $py 设为 python.exe 的完整路径。不要选 Microsoft Store 的启动别名。

~~~powershell
$py = (Get-Command python.exe -CommandType Application | Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1).Source
& $py -X utf8 -c "import sys; print(sys.executable,sys.platform,sys.version); assert sys.platform=='win32' and sys.version_info[:2]==(3,11)"
& $py -X utf8 -m unittest discover -v
& $py -X utf8 test_pilot.py -v
~~~

test_pilot.py 临时在 127.0.0.1 随机端口模拟 Mattermost 和无工具 Hermes。它启动两个实际 CLI，检查 --check 不取帖、不发帖，再各处理一条新消息，断言群聊只得到 PUBLIC-ONLY，DM 只得到 DM-ONLY。完成后退出并清理临时数据。test_bridge.py 用合成 Pi 子进程测试 RPC 和旧版 JSON，也测试双 Bot 互问、去重和限流。若已有可信 Node，可以先设置 $env:PILOT_NODE_EXE 为本机 node.exe 完整路径，再运行 discover。没有 Node 或创建符号链接权限时相应测试会跳过。不要为测试提升权限。

## 2. 管理员提供测试服务和身份

- 保留 WSL 上的 Mattermost。由服务管理员提供客户端能访问的内网 DNS 名、端口、可信 TLS 证书和完整 API 根，例如 https://mm.lab.example:8443/api/v4 。如有站点子路径，在子路径后加 /api/v4。其他同事电脑上的 localhost 指向各自电脑。不要把 WSL 临时 NAT 地址当作固定 LAN 地址。若现有服务只绑定环回，交给管理员安排已批准的内网 HTTPS 入口。禁止关闭证书校验、跟随重定向、公开转发或自行改防火墙。明文 HTTP 仅支持数字回环地址。
- 管理员在 Mattermost 的 Integrations / Bot Accounts 为每人创建独立项目 Bot 和独立私聊 Bot。使用普通成员权限，关闭全频道发布及管理员权限。仅将项目 Bot、同意参与的人和明确批准的对端 Bot 加入专用私有频道。私聊 Bot 只与本人建立一对一 DM。按服务版本核实 Bot 可回复 thread、读取自身频道和成员列表。不要发给客户端管理员 token。
- 管理员通过受控渠道分别交付新测试 token、用户名、用户 ID、频道 ID、DM ID 和对端 Bot ID。管理员可从 API 的 users/me、users/username/{name}、channels/{id} 以及 DM 成员数据确认，ID 取 26 位服务器 ID。审批还需只用于验证项目私有频道、原帖和成员的凭证，尽量使用独立最小权限身份。不要在聊天或工单粘贴 token。
- 先验证证书和网络可达性，再用下文 --check 验证身份。未配置隔离测试服务和模型时停在第 1 步。

## 3. 创建独立配置

在代码目录执行一次。winfiles.py 只创建新目录，一旦已有同名目录会拒绝，不会修改旧 ACL。失败就停下排查。路径必须为本机固定盘绝对路径，不能是重定向目录、同步盘、短名、符号链接、junction、映射盘或 UNC。

~~~powershell
$base = Join-Path $env:LOCALAPPDATA 'AgentPeersPilot'
& $py .\winfiles.py $base
if ($LASTEXITCODE) { throw 'Profile creation failed' }
foreach ($name in 'project','dm','queue') {
    & $py .\winfiles.py (Join-Path $base $name)
    if ($LASTEXITCODE) { throw 'Profile creation failed' }
}
$project = Join-Path $base 'project\config.json'
$dm = Join-Path $base 'dm\config.json'
$queue = Join-Path $base 'queue\requests.sqlite'
$groupConfig = Get-Content -Raw .\examples\hermes.example.json | ConvertFrom-Json
$groupConfig.state_path = Join-Path $base 'project\state.sqlite'
$groupConfig.reference_path = (Get-Item .\examples\synthetic-reference.txt).FullName
$fragment = Get-Content -Raw .\examples\project-approval.fragment.json | ConvertFrom-Json
$fragment.approval_requests.queue_path = $queue
$groupConfig | Add-Member -NotePropertyName approval_requests -NotePropertyValue $fragment.approval_requests
$groupConfig | ConvertTo-Json -Depth 10 | Set-Content -Encoding UTF8 $project
$privateConfig = Get-Content -Raw .\examples\owner-dm.example.json | ConvertFrom-Json
$privateConfig.state_path = Join-Path $base 'dm\state.sqlite'
$privateConfig.queue_path = $queue
$note = Join-Path $base 'dm\sample.md'
'Synthetic DM fixture 438' | Set-Content -Encoding UTF8 $note
$privateConfig.sources = @{'mix-notes' = @{file = $note}}
$privateConfig | ConvertTo-Json -Depth 10 | Set-Content -Encoding UTF8 $dm
notepad.exe $project
notepad.exe $dm
~~~

在两个 JSON 中填写各自的 mattermost_url、bot_name、频道和用户 ID。群聊 human_ids 是发起人白名单，peers 将每个对端 Bot ID 映射为精确用户名。DM 的 project_channel_id 和 project_human_ids 与项目设置一致。只填环境变量名称。JSON 手工路径使用 C:/目录/文件 或转义反斜杠。保留两个独立 state_path，只有请求元数据 queue_path 共享。纯 DM 模式可删除 project_channel_id、project_verify_token_env、project_human_ids、queue_path、approval_aliases 并移除群聊 approval_requests。

群聊 reference_path 仅放可公开资料，最多 10000 字符。DM sources 仅列本人允许的单文件或目录加逐项相对文件清单，单次不超过 8 文件、24000 字节。只接受 UTF-8 文本和规定后缀。不要登记密钥、配置、状态库或个人目录。approval_aliases 是允许项目申请的子集。可设置 default_source 为明确的 DM 别名以支持直接提问。

### 选择一个已批准的本机后端

- Hermes 使用两个全新独立 profile、不同密钥和不同数字环回端口，例如 8642 和 8643。由模型管理员准备匹配版本的 API server，关闭全部工具、MCP、扩展、记忆、外部回退和非必要留存。确认模型仅在批准的本地环境处理数据。客户端启动和每次请求前检查 /v1/toolsets。普通 Hermes CLI 装好不代表可安全启用 API。
- Pi 可将 backend 替换为 examples/pi.example.json 中的对象。每个角色分别用 winfiles.py 在 $base 下新建两个空目录作为 cwd 和 agent_dir。使用可信的本机 Pi .exe 完整路径。npm 安装则把 executable 设为 node.exe 完整路径，另加 script 指向审核过的 Pi .js 或 .mjs 入口。禁止 .cmd、.bat、.ps1 和 shell 包装。只在 env_allowlist 放必要的模型变量，不能放 Bot token 或加载脚本的环境变量。先确认该版本支持 README 列出的所有隔离选项和 RPC 事件。legacy_json 仅供已验证旧版。--check 不会发起 Pi 推理。

## 4. 独立窗口启动与停止

在代码目录开两个新的 PowerShell 窗口，各自执行以下公共部分。仅在当前进程内输入临时测试密钥，禁用命令行明文、setx、.env 或 token 文件。

~~~powershell
$py = (Get-Command python.exe -CommandType Application | Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1).Source
$base = Join-Path $env:LOCALAPPDATA 'AgentPeersPilot'
function Read-PilotSecret([string]$label) {
    $secret = Read-Host $label -AsSecureString
    [System.Net.NetworkCredential]::new('', $secret).Password
}
~~~

先在项目窗口运行。若选择 Pi，替换 Hermes 密钥行为自己的模型变量。

~~~powershell
$env:MATTERMOST_BOT_TOKEN = Read-PilotSecret 'Project bot'
$env:HERMES_PILOT_KEY = Read-PilotSecret 'Project Hermes'
$config = Join-Path $base 'project\config.json'
& $py -X utf8 .\bridge.py $config --check
if ($LASTEXITCODE -eq 0) { & $py -X utf8 .\bridge.py $config }
~~~

再在 DM 窗口运行。纯 DM 模式省略验证凭证。

~~~powershell
$env:MATTERMOST_OWNER_BOT_TOKEN = Read-PilotSecret 'DM bot'
$env:MATTERMOST_PROJECT_VERIFY_TOKEN = Read-PilotSecret 'Project verifier'
$env:HERMES_OWNER_PROFILE_KEY = Read-PilotSecret 'DM Hermes'
$config = Join-Path $base 'dm\config.json'
& $py -X utf8 .\owner_dm.py $config --check
if ($LASTEXITCODE -eq 0) { & $py -X utf8 .\owner_dm.py $config }
~~~

等待 Ready 后由白名单成员新发 @hermes-peer 请向 pi-peer 确认示例数据。对端只在获准的人类根帖下澄清，有次数上限。再试 @hermes-peer !request mix-notes 。核对 DM 通知中的 root、post、别名和期限，仅在本人 DM 回复 !approve 请求ID 问题 或 !deny 请求ID。默认 900 秒，一次消费，失败也不能重用。资料答案只回本人 DM。本人可直接 DM 发送 !ask mix-notes 问题。

停止时在两窗口分别按 Ctrl+C 后关闭专用窗口，清除进程环境。保留数据库防止重复消费。不要删除锁文件来绕过冲突。更换身份或频道时创建全新配置。ACL 或路径失败请确认目录由 winfiles.py 创建，文件在该目录新建并继承 ACL，未从其他位置直接移动。不要放宽权限。

## 5. 回归矩阵与边界

| 场景 | 运行方法 | 本次结果 |
|---|---|---|
| Windows CPython 3.11 x64 | 第 1 步，指定 Node | 41 通过，跳过 Linux 探针和无权限创建的 symlink，junction 与硬链接均已验证 |
| 两个独立 Windows 进程模拟跨端 | 下述 fixture 与客户端均在 Windows | 合成 HTTP 通过 |
| Windows 到隔离 WSL | 下述步骤 | Windows → WSL 回环模拟 API 已通过 |
| Linux / WSL | 项目目录运行 env PILOT_BWRAP_TEST=1 python3 -B -m unittest discover -v | WSL Python 3.12.3 通过 35 项，跳过 8 项 Windows 专属测试 |
| Windows → 真实 WSL Mattermost 11.7.17 | 第 6 节 | 合成 Hermes HTTP 和合成 Pi RPC 联调通过 |
| 实际 LAN、两台 PC、真实模型 | 独立测试 Bot 与合成资料验收 | 待实测 |

可选跨端测试仅由有隔离 WSL 的服务维护者执行。将此版公开测试代码放在独立测试目录，确认 18765 空闲，运行 python3 test_pilot.py --fixture 。它只在 WSL 的 127.0.0.1:18765 模拟 Mattermost。需要现成的 WSL localhost 转发。确认 Windows 的该端口确实对应刚启动的测试进程，再在同一主机 Windows PowerShell 运行以下命令。每次重跑先 Ctrl+C 重启 fixture，结束后关闭它。不要为此修改网络策略。

~~~powershell
$env:PILOT_WSL_FIXTURE = '1'
try { & $py -X utf8 -m unittest test_pilot -v }
finally { Remove-Item Env:PILOT_WSL_FIXTURE }
~~~

安全边界：POSIX 保留 fcntl、O_NOFOLLOW、dir_fd 和私有权限。Windows 使用 NT 句柄拒绝重解析，在同一句柄检查链接数并读取，状态目录和数据库持有禁止删除的句柄，独占锁随连接释放。SQLite 仍按文件名管理日志，安全依赖仅当前用户可写的专用目录和可信同账户进程。两个 profile 是应用层隔离，同一 Windows 用户下的恶意程序仍能读取该用户的数据。不要在不可信机器上使用。Pi 管道有读写期限和输出上限，Windows Job Object 随进程退出清理子树。依赖 CPython 进程句柄和 Windows NT API，系统策略不允许时应停止使用。

## 6. 仅维护人员使用的真实服务器回归

普通 Windows 同事只需要前四节。以下测试要求同一主机已具备 WSL 默认普通用户、localhost 转发、Python 3.12、Mattermost 11.7.17 和 PostgreSQL 16 的程序资源。不会安装任何依赖。通过 PILOT_WSL_SOFTWARE 指定 WSL 中已审核的测试程序根目录。请先确认目录布局及程序来源。仅使用 mattermost/bin/mattermost、i18n、templates 和 pgroot 下的程序与库。不要指定现有数据库、配置、Bot、密钥或真实聊天地址。

从本项目根目录，在第 1 节选好 $py 后运行以下命令。混合模式需要可信 Node 运行时。命令会在本地临时目录创建真实服务和虚构身份，约需一到两分钟，请等待 lab exited cleanly 后再关闭窗口。

~~~powershell
& $py -X utf8 -m unittest discover -v
wsl.exe --exec env PILOT_BWRAP_TEST=1 python3 -B -m unittest discover -v
$env:PILOT_WSL_SOFTWARE = Read-Host 'WSL lab software root (absolute Linux path)'
& $py -X utf8 lab_windows.py
$env:PILOT_NODE_EXE = (Get-Command node.exe -CommandType Application | Select-Object -First 1).Source
try { & $py -X utf8 lab_windows.py }
finally { Remove-Item Env:PILOT_NODE_EXE }
~~~

- WSL 在 /tmp 新建仅当前用户可访问的临时目录。PostgreSQL 使用独立 initdb、随机端口编号和目录内的 Unix 套接字，不监听 TCP。Mattermost 用全新配置绑定 127.0.0.1 随机端口，关闭插件、公开注册和邮件通知。Windows 先核对本次随机站点标记，再用临时管理员创建合成普通用户、私有频道、三个普通 Bot 及 DM。管理员凭证不会交给客户端。项目验证使用 Alpha 的临时 Bot token。此测试仅用于可信单用户实验机。
- 两个 bridge.py 和一个 owner_dm.py 都先跑 --check 再启动。普通用户和 Bot 先互传合成文本、报告和图，核对认证下载。普通用户身份通过 API 发起 @，核对同一 root 下 Alpha、Bravo、Alpha 三条回复。再在该线程申请 notes，核对 DM 通知的 root 和 origin，消费一次后第二次批准必须被拒绝。只有 DM 后端收到 PRIVATE-438，群聊不得包含 438。
- 仅暂停本次启动的服务子进程 21 秒，三个客户端应分别记录 TimeoutError。恢复后发送新的 DM 与新群聊根帖，检查 DM 回复数量、原线程计数、新线程三条回复及推理次数。测试通过 Windows terminate 停止三个进程并等待退出，随后关闭临时服务器、数据库并清理临时目录。日常前台窗口仍用 Ctrl+C。本测试没有模拟键盘操作。
- 默认后端由 Windows 回环模拟 Hermes API。指定 PILOT_NODE_EXE 后 Bravo 改为 examples/synthetic-pi.js 合成 RPC，Alpha 和 DM 仍使用分开的模拟 Hermes 身份。没有调用真实模型或日常 Agent，未验证多人跨机器 LAN、TLS、真实模型质量或界面点击。
- WSL 测试文件使用 Linux 原生临时目录。若在 Windows 挂载盘上运行客户端，状态和密钥仍应放在 Linux 私有文件系统，不能依赖挂载盘的 POSIX 权限映射。重启检查失败时请排查目录和权限，不要关闭校验。

项目线程与记忆请参阅 [README](README.md) 的“当前线程和自选项目记忆”。同一份 PowerShell 启动命令适用。
