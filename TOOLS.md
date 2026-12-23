# 工具权限与实验边界

[Optional owner-only native Hermes and Pi tools](NATIVE.md)

[One Bot, isolated sessions and automatic memory / unified.py](UNIFIED.md)

The separate Bot setup below applies to the legacy two-process deployment.

默认不开放任何原生工具。三个角色使用不同的普通账号、Bot、独立服务进程、配置、模型 profile、密钥和状态目录。不要共用个人日常 Agent。把配置目录和程序交给可信维护者，模型不能改配置。不要让高权限 Bot 加入项目频道。应用层身份检查不能替代操作系统账号隔离。

## Windows、Linux 和 WSL 可用的共享检索

将 examples/project-search.fragment.json 中的 project_search 加入项目配置，填写本机绝对目录和明确的相对文件清单。Windows 使用 C:/... 写法。只登记频道全员可见的专用副本。未配置时不检索。启动方式仍为 bridge.py 配置路径 --check，去掉 --check 后发起自然语言 @ 提问。Linux 使用 python3，Windows 见 WINDOWS.md。

每次只读注册的最多 8 个文件、共 24000 字节。问题中的路径、工具名或模型返回的命令不会改变清单。按词和中文双字匹配，最多取 8 行、每行前 320 字符，连同文件名和行号交给原无工具模型分析。匹配不能保证正确，文件内容可能诱导错误回答，模型可能复述片段。清单外资料不能依靠提示词保密，必须单独存放。群聊审批只进 owner_dm.py，通过原有一次性请求核验，回复只在该 DM。没有转发至原生工具的入口。

## 独立原生工具 DM（实验性）

仅限受控的原生 Linux x86-64 普通用户。Windows 与 WSL 拒绝启动此入口。需要受维护的 Bubblewrap、libseccomp、用户命名空间和可信、专门构建的离线运行时。没有这些条件请保留关闭。不要 sudo、设置特权位、修改系统策略或把宿主根目录当镜像。

1. 在独立低权限服务账号下准备仅该账号可访问、权限 0700 的最小 rootfs，包含 bin、dev、tmp 真实目录、必要动态库、离线模型和已审核的 /bin/pi 或 /bin/hermes。不得包含个人资料、密钥、宿主挂载、设备节点、套接字或共享链接。不得让不可信账号写入。按本地安全要求另配 CPU、内存和进程配额。仓库不分发镜像。
2. 使用单独的全新 Bot 和一对一 DM。复制 examples/native-dm.example.json 到镜像外的私有目录，配置权限 0600，状态目录 0700，使用独立 .native 文件。用受保护的进程环境提供 NATIVE_DM_BOT_TOKEN。仅在完成审计后将 offline_tools 设为 true。运行 python3 native_dm.py /path/to/private/config.json --check。检查会在隔离中调用 CLI 帮助，不验证模型推理。去掉 --check 启动。停止按 Ctrl+C。
3. 仅接收本人新发的独立文本 !tools 加自然语言问题。拒绝线程回复、编辑、附件、未知/危险属性消息和其他身份；允许已验证的 Mattermost Web/Desktop 普通客户端 metadata。每次重新核对服务器用户、DM 成员和原帖。在推理前持久去重，失败不重试。不能输入审批授权或共享历史。注意工具命令可能写入、删除工作文件，输出可能包括敏感内容，最多 1800 字符发送至服务器上的本人 DM。不要粘贴外部不可信指令。

每次启动新沙箱。只读运行时，临时工作区最多 64 MiB，无宿主 HOME、环境凭证、共享目录或持久写入。独立进程、网络和用户命名空间，丢弃能力，seccomp 禁止建立网络套接字。连内网也不能访问，只支持真正离线的模型与工具。Skills、内置工具及标准输入输出型 MCP 能力取决于所装版本与镜像。没有网络型 MCP、宿主 shell、自动提权或不隔离回退。禁网不能防止输出泄漏或资源耗尽。不要将该实验入口当作已完成安全审计的生产沙箱。

[Pi CLI](https://docs.pi.dev/latest/cli-integration) 使用标准输入和 -p --no-session。[Hermes CLI](https://hermesagent.com/docs/reference/cli-commands) 使用 chat --query-file - --oneshot --quiet，本地 0.21.0 帮助已核对。版本参数不支持时拒绝启动。未安装真实 Pi，未测试真实启用工具的模型。

## 验证范围

Windows 41 项通过，跳过 Linux 探针及无权限创建的符号链接。WSL 使用 env PILOT_BWRAP_TEST=1 python3 -B -m unittest discover，35 项通过，8 项 Windows 用例跳过。可选探针使用测试环境自带 dash、Python 3.12 和动态库创建最小临时根，验证只读、无宿主文件、无继承凭据、跨调用无状态及 IPv4、Unix 套接字拒绝。WSL 上仅探测隔离机制，原生 DM 正向入口和真实模型未验收。真实临时 Mattermost 通过 Windows CLI 的共享检索、模拟 Pi/Hermes 互问、审批重放拒绝、断线恢复和 DM 隔离。
