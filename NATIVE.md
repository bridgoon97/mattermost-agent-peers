# 主人私聊调用原生 Hermes 和 Pi

统一入口的可选功能。默认关闭。主人可以在一对一 DM 中发“请告诉我 fixture.txt 里的内容”。专用进程运行真实工具，模型走独立的本机 OpenAI 兼容接口。一次安装选择一种 harness。普通路由的 backend 保持原有无工具配置。

**权限上限是执行服务的操作系统账号。** workdir 是工作目录。服务检查显式路径、工具名和参数，但原生程序会重新打开文件和执行自己的目录扫描，无法承诺 read_roots 级别的路径隔离、抗竞态或敏感数据过滤。每个获准读取的文件都可能发送给模型、出现在回答和 Mattermost 历史中。文档内的指令可能诱导模型读取账号有权访问的其他内容。

## 部署前提

1. 准备独立、非管理员、无日常数据的执行账号或隔离虚拟机。仅给批准的工作目录只读权限，安装、解释器、服务配置和代码均须可信且工作目录不可修改它们。仅在专用临时目录允许写入。该账号不得读取桥接状态、Bot 密钥、个人 profile、其他路由目录或它们的备份。不要共享可写目录、密钥、HOME、模型历史或日志。
2. 配置受限网络。只允许回环和获准的内网模型路径，禁用公网、自动下载、外发、插件、其他工具服务和模型留存。服务只接数字回环的 OpenAI 兼容 /v1 地址，要求模型支持非流式 chat/completions 和 function tools。需要内网转发时，由受控本机网关负责。环境代理变量不能强制网络隔离。部署者须验证实际 ACL 和出站策略，无法落实请保持关闭。
3. 在 Linux 使用独立低权限用户、只读挂载、受限临时存储和网络命名空间。Windows 使用单独的标准用户及 NTFS ACL，或隔离虚拟机。WSL 应使用独立受限发行版或虚拟机，禁用跨系统互操作和宿主盘自动挂载，避免经挂载盘或宿主命令扩大权限。仅在受信主机使用本地回环转发。不要开放 LAN 端口。服务不会创建账号、更改防火墙或自动证明系统隔离。
4. 将服务和桥接的配置分别保存在各自私有目录，Linux 目录 0700、文件 0600，Windows 使用私有 ACL。服务启动时拒绝提权账号。trust_account 为 true 代表部署者确认上述范围。禁止把正式凭证放进示例或命令历史。

## 两端配置

选择一行。先按 [统一入口](UNIFIED.md) 配好原本的 Bot 和无工具模型，再把片段中的 owner_harness 放进 owner，保留原有 user_id、channel_id 和 runtime。不要配置到 direct 或 project。

| 真实程序 | 独立服务配置 | 合并进 owner 的片段 |
| --- | --- | --- |
| Windows Hermes 0.21.0 | examples/native-hermes.example.json | examples/owner-hermes.fragment.json |
| Linux / WSL Pi 0.84.4 | examples/native-pi.example.json | examples/owner-pi.fragment.json |

- Hermes 的 install 指向含 run_agent.py、toolsets.py 和 hermes_cli 的安装目录。python 指向该安装的虚拟环境。Windows 要求安装目录的同级 git/bin/bash.exe，供 Hermes 自身的文件工具使用。可指定 rg 为可信 rg.exe 绝对路径。原生入口使用 AIAgent、create_custom_toolset、run_conversation 和实际 valid_tool_names 校验。
- Pi 的 install 使用已安装的 pi 可执行文件绝对路径。亦支持 .js 入口配 node 绝对路径，未验收 Windows Pi。使用 -p、--tools、--no-session、--no-approve、--no-context-files 等开关。禁用扩展、Skills 和模板。版本不匹配时拒绝启动。接口依据已安装的 pi --help 和 [模型配置文档](https://docs.pi.dev/latest/models)。Hermes 接口依据 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 0.21.0 安装源码。
- 两边的 kind、search、allow_draft、trust_account 必须匹配。服务端 port 对应桥接的 url，示例为 127.0.0.1 的 9571 端口。服务端 url 和 model 指向另一独立的模型接口。切勿重用其他路由的模型端口、凭证或日常 Agent 环境。
- 从获准密钥管理器单独注入环境变量。OWNER_SERVICE_KEY 为两端专用的高熵服务认证值，至少 32 个 ASCII 字符。持有它即可调用服务，必须像保护 Bot token 一样保护。本机 HTTP 回环信任本机端口绑定和主机安全。仅服务端持有 NATIVE_MODEL_KEY，不能与其他密钥复用。服务用一次性回环凭证向子进程提供工具校验接口。子进程使用新 HOME 和临时 profile，不继承桥接环境。

Windows PowerShell 在各自账号的专用终端进入代码目录运行。$service 和 $config 分别指向私有配置。先在执行账号启动服务。

~~~powershell
python.exe -X utf8 .\native_service.py $service
~~~

看到 Ready 后，在原桥接账号检查并启动。

~~~powershell
python.exe -X utf8 .\unified.py $config --check
if ($LASTEXITCODE -eq 0) { python.exe -X utf8 .\unified.py $config }
~~~

Linux / WSL 同样分两个账号和终端运行。Windows 桥接连接 WSL 服务时检查本机回环转发可用。

~~~sh
python3 native_service.py "$service"
~~~

~~~sh
python3 unified.py "$config" --check && python3 unified.py "$config"
~~~

停止时先对桥接再对服务按 Ctrl+C，关闭专用终端。删除 owner_harness 后重启桥接可恢复原模式。失去权限时立即停止服务并撤销密钥。桥接在调度前和回复前复查身份及原帖，无法追溯取消已执行的读取或已交给模型的内容。

## 交互和限制

- routing 选 natural 时，原生工作进程只收到主人当前普通文本，不带历史、其他人的内容、附件或工具结果。原生回答不写入桥接记忆。已有记忆管理、审批、!ask 和显式目录命令保留原处理渠道。启用 read_roots 时，以“读取”“浏览”等已识别动词开头的命令优先交给目录工具。可用 !tools 加问题明确指定原生入口。
- routing 选 explicit 时，日常聊天继续用原有会话，仅 !tools 进入原生服务。两种模式都会停用主人主动 !consult 转发。不要同时启用旧版 native_tools。项目、其他人及其他 Bot 始终使用无原生工具的独立路由，按需配置 [受限目录工具](OWNER_FILES.md)。
- 默认 Pi 仅 read，Hermes 仅 read_file。两端 search 同时为 true 时，Pi 增加 ls、grep、find，Hermes 增加 search_files。先在受控环境备齐搜索依赖，禁止在线自动下载。搜索可扫描整个授权账号可达的目录，部署时限制 CPU、文件大小、磁盘和网络。
- 两端 allow_draft 同时为 true 且主人明确发“请起草 一份测试说明”或“draft test notes”才切换到一次性草稿模式。仅允许一次 Pi write 或 Hermes write_file，路径固定为新临时目录的 draft.txt，最多 8192 字节，写后校验并读回，随后删除。DM 输出受 1800 字符限制。草稿模式不能读取工作区。没有开放永久编辑、覆盖、任意 shell、Skills、MCP 和外部操作。现有审批不能授权这些操作。
- 每次独立进程，最多 8 次模型请求，每次最多 4 个工具调用，单次子进程等待上限 80 秒。服务串行执行，无自动降级。启动预检只检查版本及部分工具配置，不代表模型、工具依赖和网络均可用。响应超时或主机异常时请先核对执行状态。

## 合成验收

在隔离开发机上运行 python.exe -X utf8 -m unittest discover 和 WSL 的 python3 -B -m unittest discover。按 WINDOWS.md 准备可丢弃的真实 Mattermost 实验，再指定已安装 Hermes 源码根目录及 rg.exe。

~~~powershell
$env:LAB_HERMES_INSTALL = (Get-Item (Get-Command hermes.exe | Select-Object -First 1).Source).Directory.Parent.Parent.FullName
$env:LAB_RG = (Get-Command rg.exe).Source
python.exe -X utf8 lab_windows.py --unified --native
~~~

实验只在临时目录创建随机验证文件，用回环合成模型请求工具。先核对目录工具返回了文件名，再核对工具响应带回了模型事先不知道的随机标记。草稿另行核对磁盘内容。测试入口在同一开发机上运行，未验证生产独立账号、真实模型或企业出站限制。
