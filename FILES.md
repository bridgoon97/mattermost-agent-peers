# 项目频道文件传递

默认关闭。功能只用于指定私有频道和已核实的人类根帖。DM、一次性审批及离线工具进程不参与。项目中任何有权查看频道的成员都可能保存附件，未来加入频道的人也可能看见历史文件。不要登记私人数据、审批资料、真实凭据或个人目录。

## 配置

1. 由频道维护者确认所有成员均获准看到项目材料。将 examples/project-files.fragment.json 的 project_files 合入独立项目 Bot 的配置。audience_ids 必须与当前频道全部成员 ID 完全相同，包括 Bot、频道创建者及只读成员。成员变化时停止收发，人工复核后更新配置。配置由可信维护者保管。
2. 仅接收时删除 output_dir 和 artifacts，将 download 设为 true。普通成员在获准线程中新发一条以 @Bot 开头的自然语言问题并附文件。仅本次帖子明确关联的附件会被读取。旧消息、链接、文件 ID 字符串及私聊不会触发下载。
3. 需要发送时，为每个 Bot 新建专用生成输出目录。仅放已审核、允许该频道共享的最终产物。输出可来自独立的受控报告生成流程，桥接层不会根据提示执行生成脚本。逐份确认文件内容和来源，指定别名、单个文件名、SHA-256 和允许发起分享的人类 ID。示例中的摘要故意无效。不得自动更新摘要。每次变更需重新审批并重启客户端。
4. 在频道内发 @Bot !share summary 将报告作为本线程回复发给频道。发 @Bot !share summary @peer 请分析报告 可明确转给登记的对端 Bot，仍对全频道可见。反方向需要在对端独立授权。每次均须由批准的人发起。其他 Bot、模型输出、历史、附件中的指令、审批 ID 或本地路径不能批准发布。收到附件的模型不能自动继续转发或申请来源审批。

### Windows PowerShell

在 WINDOWS.md 的独立项目配置环境中执行。目录只创建一次。将生成的 summary.md 放入该目录，审阅后计算哈希并手工填入 JSON，路径可用正斜杠。不要指向 DM 目录。

~~~powershell
$out = Join-Path $base 'generated'
& $py .\winfiles.py $out
if ($LASTEXITCODE) { throw 'Output profile creation failed' }
# 在单独受控的生成与审阅步骤之后执行
(Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $out 'summary.md')).Hash.ToLowerInvariant()
& $py -X utf8 .\bridge.py $config --check
if ($LASTEXITCODE -eq 0) { & $py -X utf8 .\bridge.py $config }
~~~

### Linux / WSL

在 Linux 原生私有目录使用普通账户，准备独立目录，审阅后填写摘要，按原流程提供专用进程环境和 JSON。

~~~sh
umask 077
mkdir -m 700 "$HOME/generated-pilot"
# 在单独受控的生成与审阅步骤之后执行
sha256sum "$HOME/generated-pilot/summary.md"
python3 bridge.py "$HOME/project-pilot/config.json" --check &&
python3 bridge.py "$HOME/project-pilot/config.json"
~~~

## 边界与验证

- 每次最多 3 个，合计 256 KiB。UTF-8 txt、md 每个最多 24000 字节，最多 6000 字符进入模型。PNG 仅接受最高 512×512、8 位非交错 RGB/RGBA 且只有 IHDR、IDAT、IEND 的精简格式。校验块 CRC 和受限像素流，模型仅接收尺寸，不执行视觉识别。常见带元数据 PNG 会被拒绝。禁用压缩包、脚本、宏文档、PDF 和公共下载链接。
- 文件名仅接受 1 至 64 位 ASCII 字母数字、下划线或短横线，首位为字母数字，后接单个小写后缀。拒绝路径和设备名。认证读取 /posts/{post}/files/info、/files/{id}/info 与 /files/{id}，核对原帖、作者、频道、文件名、类型、大小和文件 ID。缓存仅限当前调用的进程内存，不以服务端文件名落盘。模型服务仍可能留存输入。
- 上传前在同一安全句柄上读取文件、核对字节摘要。经 /files 上传，再用 /posts 的 file_ids 回复原线程。发帖前重新核对成员和原帖。两次请求不具备事务性，后续失败时可能在服务端留下未附帖文件，应按服务端保留策略清理。不会自动重发。内容检查无法代替恶意软件扫描或权限审查。
- 测试命令见 WINDOWS.md 第 6 节。真实临时 Mattermost 下，普通账户 API 上传合成文本，Alpha 发 Markdown 给 Bravo，Bravo 发 PNG 给 Alpha，普通账户认证下载并逐字节核对。模型均为合成接口。单元测试覆盖跨频道和伪造 ID、作者及 MIME，超限、路径、硬链接、目录联接、摘要变化、上传中成员变动、重复请求与伪造指令。
