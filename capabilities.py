"""Route-local read-only capability summaries (not model instructions)."""
import re
HELP=re.compile(r"(?:help|!help|帮助|使用说明|你能访问哪些目录(?:/权限)?[?？]?|查看可用目录|查看可用权限|查看可用Agent|list-agents|list-aliases|你在忙吗[?？]?)",re.I)


def describe(browser=None, peers=(), attachments=False, temp_aliases=(), status=False, owner_native=False):
    aliases=sorted(browser.aliases) if browser else []
    profile = getattr(browser, "profile", None)
    native = "仅主人专用入口，按已配置能力限制" if owner_native else "未开放"
    if profile:
        native = ("隔离 Pi SDK read、ls、find" if profile.reader else "未启用 Pi SDK") + "；原生 grep、Hermes 工具和可执行扩展不可用"
    lines=["当前会话权限（不显示本机路径）", "目录别名："+("、".join(aliases) if aliases else "无别名；未配置或仅允许明确路径" if browser else "未开放"),
           "可咨询 Agent："+("、".join(sorted(peers)) if peers else "无"),
           "文件附件："+("已按本会话配置" if attachments else "未开放"),
           "原生工具："+native,
           "工作状态："+("原消息反应" if status=="reaction" else "独立状态帖" if status else "关闭")]
    if profile:
        lines.append("已审核文本 Skill：" + ("、".join(sorted(profile.catalog)) or "无"))
    if temp_aliases: lines.append("可申请临时权限（未自动授予）："+"、".join(sorted(temp_aliases)))
    lines.extend(["目录命令：列出 repo、搜索 repo 关键词、读取 repo/file.py 40-80、下一页（替换真实别名）", "仅当前请求已进入处理；其他会话及外部 Agent 的忙闲状态不可见。"])
    return "\n".join(lines)
