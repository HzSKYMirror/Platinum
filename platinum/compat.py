"""兼容层：处理 MC 26.3+ 的 ``System chat:`` 前缀。

从 Minecraft 26.3 起，服务端会为系统广播（死亡、加入/离开、进度等）额外输出一条
``System chat: <原始消息>`` 日志行。mg_events 的死亡正则要求整行 ``^...$`` 精确匹配，
带上前缀后匹配失败，导致 ``PlayerDeathEvent`` 不再派发、死亡消息无法转发。

本 InfoFilter 在 info 进入 MCDR / mg_events 处理前：
- 对 ``System chat:`` 行，若是死亡消息（优先复用 mg_events 的死亡模板精确判定），
  去掉前缀，使 mg_events 能正常解析并派发死亡事件；
- 对加入/离开行（``X joined the game`` / ``X left the game``）不处理，避免 MCDR core 重复触发。
"""

import re
from typing import Optional

from mcdreforged.api.all import Info, InfoFilter


_SYSTEM_CHAT_RE = re.compile(r"^\s*System chat:\s*", re.IGNORECASE)
# MCDR core 用这些行识别加入/离开，剥离前缀后可能造成重复触发，保持原样
_JOIN_LEAVE_RE = re.compile(r"^.+ (?:joined|left) the game$")


def _is_death_line(text: str) -> Optional[bool]:
	"""优先用 mg_events 的死亡模板精确判定该文本是否为死亡消息。

	返回 True/False 表示可判定；返回 None 表示无法判定（mg_events 未安装、模板尚未
	加载或内部结构变化），调用方应退化为启发式处理。
	"""
	try:
		from mg_events.utils import get_raw_locale
		import mg_events.data.template as _tpl
		from mg_events.parser import death as _mg_death

		raw = get_raw_locale()
		templates = getattr(_tpl, "death", None) or {}
		template = templates.get(raw) if isinstance(templates, dict) else None
		if not template:
			return None
		return _mg_death.parse(template, text) is not None
	except Exception:
		return None


class SystemChatNormalizer(InfoFilter):
	"""剥离 MC 26.3+ 给系统广播附加的 ``System chat:`` 前缀（仅死亡行）。"""

	def filter_server_info(self, info: Info) -> Optional[bool]:
		content = info.content
		if not content:
			return None
		m = _SYSTEM_CHAT_RE.match(content)
		if not m:
			return None
		inner = content[m.end():]
		if not inner:
			return None
		verdict = _is_death_line(inner)
		if verdict is None:
			# mg_events 模板尚未就绪或内部结构变化：退化为「非加入/离开即视为需剥离」
			verdict = not _JOIN_LEAVE_RE.match(inner)
		if verdict:
			# 就地改写共享 info，使后续 mg_events 的 GENERAL_INFO 监听能正确解析死亡
			info.content = inner
		return None
