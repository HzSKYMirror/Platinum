"""Platinum 工具函数：文本清洗与模板渲染。

Satori 消息 content 为 XML 片段，元素在 ``elements`` 数组中；这里负责把收到的
消息还原为纯文本，并把模板中的 ``{xx}`` 占位符安全替换掉。
"""

import html
import re
from typing import Any, Mapping, Optional

COLOR_CODE_RE = re.compile(r"\u00a7.")
_TAG_RE = re.compile(r"<[^>]*>")
_PLACEHOLDER_RE = re.compile(r"\{(\w+)\}")
# Cf/Cc 不可见字符与 Hangul 填充符：昵称里的 RLI/LRI 等会让 MC 显示成方块
_INVISIBLE_RE = re.compile(
	r"[\u115f\u1160\u3164\uffa0\u2800"
	r"\u0000-\u001f\u007f-\u009f"
	r"\u00ad\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891\u08e2"
	r"\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f"
	r"\ufeff\ufff9-\ufffb]"
)

def strip_color(text: str) -> str:
	"""去掉 Minecraft 的 § 颜色/格式符号。"""
	return COLOR_CODE_RE.sub("", text or "")


def strip_satori_tags(content: str) -> str:
	"""去掉 Satori content 中的 XML 标签并反转义实体。"""
	return html.unescape(_TAG_RE.sub("", content or ""))


def sanitize_display(text: str) -> str:
	"""清洗用于 Minecraft 显示的文本：去掉不可见格式符(Cf)、控制符(Cc)与填充符。

	QQ 昵称常带 U+2066~U+2069 之类的 RTL/LTR 隔离符，MC 里会显示成 [RLI] 方块。
	"""
	if not text:
		return ""
	return strip_color(_INVISIBLE_RE.sub("", str(text))).strip()


def render(template: str, mapping: Mapping[str, Any]) -> str:
	"""把模板中的 ``{name}`` 用 mapping 替换；未知占位符原样保留，绝不抛异常。"""

	def repl(match: "re.Match[str]") -> str:
		key = match.group(1)
		if key in mapping and mapping[key] is not None:
			return str(mapping[key])
		return match.group(0)

	return _PLACEHOLDER_RE.sub(repl, template or "")


def _attr(element: Mapping[str, Any], key: str, default: Any = None) -> Any:
	attrs = element.get("attrs")
	if isinstance(attrs, Mapping):
		value = attrs.get(key)
		if value is not None:
			return value
	return element.get(key, default)


def message_to_text(message: Mapping[str, Any]) -> str:
	"""从 Satori message 对象提取可读纯文本。优先用 elements，其次解析 content。"""
	message = message or {}
	elements = message.get("elements")
	if isinstance(elements, list) and elements:
		parts = []
		for el in elements:
			if not isinstance(el, Mapping):
				continue
			etype = el.get("type")
			if etype in ("text", "plain"):
				# 不同适配器文本可能放在 attrs.content / attrs.text / 元素自带字段
				value = _attr(el, "content") or _attr(el, "text") or el.get("text") or el.get("content")
				if value is not None:
					parts.append(str(value))
			elif etype == "at":
				name = _attr(el, "name") or _attr(el, "id") or ""
				parts.append("@" + str(name))
			elif etype in ("img", "image", "picture"):
				parts.append("[图片]")
			elif etype in ("face", "emoji"):
				parts.append("[表情]")
			elif etype == "quote":
				continue
			# 其它类型（audio/video/file 等）忽略
		text = "".join(parts).strip()
		if text:
			return text
		# elements 没取到内容时回退到 content 字段
	return strip_satori_tags(str(message.get("content", "") or "")).strip()


def _pick(mapping: Any, *keys: str) -> Optional[Any]:
	if not isinstance(mapping, Mapping):
		return None
	for key in keys:
		value = mapping.get(key)
		if value not in (None, ""):
			return value
	return None


def _event_field(event: Mapping[str, Any], section: str, field: str) -> Optional[str]:
	msg = event.get("message") or {}
	for source in (msg, event):
		if isinstance(source, Mapping):
			value = _pick(source.get(section), field)
			if value is not None:
				return str(value)
	return None


def event_channel_id(event: Mapping[str, Any]) -> Optional[str]:
	return _event_field(event, "channel", "id")


def event_guild_id(event: Mapping[str, Any]) -> Optional[str]:
	return _event_field(event, "guild", "id")


def event_sender(event: Mapping[str, Any]):
	"""返回 (显示名, 用户ID)。"""
	msg = event.get("message") or {}
	member = msg.get("member") if isinstance(msg, Mapping) else None
	if not isinstance(member, Mapping):
		member = event.get("member") if isinstance(event.get("member"), Mapping) else {}
	user = None
	if isinstance(msg, Mapping) and isinstance(msg.get("user"), Mapping):
		user = msg.get("user")
	elif isinstance(event.get("user"), Mapping):
		user = event.get("user")
	elif isinstance(member, Mapping) and isinstance(member.get("user"), Mapping):
		user = member.get("user")
	if not isinstance(user, Mapping):
		user = {}
	name = _pick(member, "nick", "name") or _pick(user, "nick", "name")
	uid = _event_field(event, "user", "id") or _pick(member.get("user"), "id")
	if name is None and uid is not None:
		name = str(uid)
	return (str(name) if name is not None else "未知"), (str(uid) if uid is not None else "")


def event_group_name(event: Mapping[str, Any]) -> str:
	name = _event_field(event, "guild", "name") or _event_field(event, "channel", "name")
	if name:
		return str(name)
	return str(event_guild_id(event) or event_channel_id(event) or "")
