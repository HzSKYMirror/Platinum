"""Platinum 配置（YAML，带注释模板）。

首次加载在数据目录生成 ``config.yml``（带注释）；之后读取并在内存里补齐缺省字段。
访问令牌不写死在源码里：优先读 ``config.yml`` 的 ``satori.token``，
留空再读环境变量 ``PLATINUM_SATORI_TOKEN``。
"""

import os
import re
from io import StringIO
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from mcdreforged.api.all import PluginServerInterface, Serializable

try:
	from ruamel.yaml import YAML
except ImportError:  # pragma: no cover - MCDR 自带 ruamel.yaml
	YAML = None  # type: ignore


CONFIG_FILE_NAME = "config.yml"

# 访问令牌来源优先级：config.yml 的 satori.token -> 环境变量 PLATINUM_SATORI_TOKEN
TOKEN_ENV_VAR = "PLATINUM_SATORI_TOKEN"

class SatoriSettings(Serializable):
	host: str = "127.0.0.1"
	port: int = 5600
	# 访问令牌，明文写在这里/生成的 config.yml 即可；留空则回退环境变量
	token: str = ""
	# 机器人所在平台 / 自身 ID；留空则自动取 READY 返回的第一个登录账号
	platform: str = ""
	self_id: str = ""
	secure: bool = False
	reconnect_min_seconds: float = 1.0
	reconnect_max_seconds: float = 30.0
	# 最大连续重连次数；超过后停止重连，需重启插件才会再次尝试（<=0 表示无限重连）
	max_reconnect_times: int = 10


class MessageFormat(Serializable):
	game_to_group: str = "<{player}> {message}"
	group_to_game: str = "[{group}] {sender}: {message}"
	join: str = "🟢 {player} 加入了艾欧尼亚"
	leave: str = "🔴 {player} 转投了诺克萨斯"
	death: str = "💀 {message}"


class Config(Serializable):
	enabled: bool = True
	# 调试：把收到的每条群消息的 channel/guild/发送者打到日志（用于确认群 openid）
	debug: bool = False
	satori: SatoriSettings = SatoriSettings()

	# 转发方向开关
	forward_game_to_group: bool = True
	forward_group_to_game: bool = True
	forward_join: bool = True
	forward_leave: bool = True
	forward_death: bool = True

	# 群设置：forward_groups=游戏->群目标；listen_groups=群->游戏来源，可分别设置
	# 用 List[Any] 以兼容用户填裸数字群号（如 123456789），运行时统一转字符串
	# listen_groups 支持每个群ID下带一个 name（自定义群显示名），见模板说明
	forward_groups: List[Any] = []
	listen_groups: List[Any] = []
	# 群名映射（内部/兼容用）：群 openid -> 显示名。
	# 正常无需手填：name 直接写在 listen_groups 对应群项下即可；此字段仅为兼容旧配置保留。
	group_names: Any = []

	# 群->游戏：群消息需以此前缀开头才转发（前缀会被去掉）；留空表示不过滤
	group_to_game_prefix: str = ""
	# 群->游戏：仅当服务器有玩家在线时才转发
	only_when_players_online: bool = True

	# 过滤词（命中任一词则不转发，双向生效）
	filter_words: List[Any] = ["fuck", "操", "shit", "台湾"]
	# 固定为忽略大小写（不再对外暴露配置项）
	filter_case_sensitive: bool = False

	format: MessageFormat = MessageFormat()

	# 固定为 true，转发前始终去除 Minecraft § 颜色符号（不再对外暴露配置项）
	strip_color_codes: bool = True
	death_locale: str = "zh_cn"


_DEFAULT_YAML_TEMPLATE = """# Platinum（铂）配置文件 —— 群服互联
# 基于 Satori 协议
# 修改后执行: !!MCDR reload plugin  生效
# 依赖前置插件: mg_events（死亡事件）、online_player_api（判断在线玩家）

enabled: true
debug: false          # 调试：打印收到的每条群消息的 channel/guild/发送者（确认群 openid 用）

# ===== Satori 连接 =====
satori:
  host: "127.0.0.1"
  port: 5600
  # 访问令牌（Authorization: Bearer <token>）
  # 直接明文填写即可；留空则回退环境变量 PLATINUM_SATORI_TOKEN
  token: ""
  # 机器人所在平台与自身 ID；留空则自动使用 READY 返回的第一个登录账号
  platform: ""
  self_id: ""
  # 是否使用 https / wss（局域网测试一般为 false）
  secure: false
  reconnect_min_seconds: 1.0
  reconnect_max_seconds: 30.0
  # 最大连续重连次数；超过后将停止重连，需重启插件才会再次尝试（<=0 表示无限重连）
  max_reconnect_times: 10

# ===== 转发开关 =====
forward_game_to_group: true   # 游戏内玩家聊天 -> 群
forward_group_to_game: true   # 群消息 -> 游戏
forward_join: true            # 玩家加入 -> 群
forward_leave: true           # 玩家离开 -> 群
forward_death: true           # 玩家死亡 -> 群

# ===== 群设置（监听群、转发群可分别设置）=====
# 游戏 -> 群：转发目标群，可多个。
#   QQ 官方机器人填 group_openid（哈希，如 FDEE23093075EAC19160F1E8378E61CD）；普通群填群号（数字加引号）
forward_groups:
#  - "123456789"
#  - FDEE23093075EAC19160F1E8378E61CD
#
# 群 -> 游戏：监听的群，可多个。每个群可在群 ID 下一级用 name 自定义群显示名（显示在游戏里的 [群名]）；
#   不写 name 则自动向 Satori 查询真实群名并缓存。
#   格式：- 群ID:  然后换行、缩进写 name: "自定义群名"
listen_groups:
#  - FDEE23093075EAC19160F1E8378E61CD:
#      name: "云镜之端"
#  - "987654321"          # 不需要自定义名字时，直接写群 ID 即可

# ===== 群 -> 游戏 =====
# 群消息需以此为前缀才转发进游戏（前缀会被去掉）；留空表示不过滤
group_to_game_prefix: ""
# 仅当服务器有玩家在线时，才把群消息转发进游戏
only_when_players_online: true

# ===== 过滤 =====
# 命中以下任一关键词的消息不转发（双向生效，固定忽略大小写）
filter_words:
  - "fuck"
  - "操"
  - "shit"
  - "台湾"

# ===== 消息格式 =====
# 占位符: {player} 玩家名 / {message} 消息 / {sender} 群昵称 / {group} 群号或群名
format:
  game_to_group: "<{player}> {message}"
  group_to_game: "[{group}] {sender}: {message}"
  join: "🟢 {player} 加入了艾欧尼亚"
  leave: "🔴 {player} 转投了诺克萨斯"
  death: "💀 {message}"

# ===== 其它 =====
death_locale: "zh_cn"     # 使用 mg_events 死亡消息的语言（en_us / zh_cn ...）
"""


def build_default_yaml() -> str:
	return _DEFAULT_YAML_TEMPLATE


def config_file_path(server: PluginServerInterface) -> Path:
	return Path(server.get_data_folder()) / CONFIG_FILE_NAME


def _load_yaml(text: str):
	if YAML is None:
		raise RuntimeError("ruamel.yaml 不可用，无法解析 YAML 配置")
	yaml = YAML(typ="safe")
	return yaml.load(StringIO(text))


_LISTEN_BLOCK_RE = re.compile(r"^(\s*)listen_groups\s*:\s*$")
_SEQ_SCALAR_RE = re.compile(r"^(\s*)-\s+(\S.*?)\s*$")
_PROP_LINE_RE = re.compile(r"^\s+[A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*\s*:")
_EMPTY_FLOW_KEY_RE = re.compile(r"^(\s*)(listen_groups|forward_groups)\s*:\s*\[\]\s*(?:#.*)?$")


def _fix_empty_flow_before_block(raw: str) -> str:
	"""把 ``listen_groups: []`` / ``forward_groups: []`` 规范化成块写法 ``listen_groups:`` / ``forward_groups:``。

	原因：``xxx: []`` 后面再接块列表项属非法 YAML；且用户偏好不再使用 ``[]`` 写法。
	这里统一去掉这两个键上的空 ``[]``（保留其它内容），使其成为空块 / 后续可接 ``- `` 列表项。
	"""
	lines = raw.splitlines()
	out: List[str] = []
	for line in lines:
		m = _EMPTY_FLOW_KEY_RE.match(line)
		if m:
			out.append(f"{m.group(1)}{m.group(2)}:")
			continue
		out.append(line)
	return "\n".join(out) + ("\n" if raw.endswith("\n") else "")


def _fix_broken_listen_items(raw: str) -> str:
	"""兼容误写的 YAML：``- 群ID`` 换行后再写 ``name:``（群ID后缺冒号，属非法 YAML）。

	把
		listen_groups:
		  - FDEE...。
		    name: 云镜之端
	自动改写为合法的
		listen_groups:
		  - FDEE...:
		      name: 云镜之端
	仅作用于 ``listen_groups`` 块，且只在把裸标量列表项后面紧跟同名/属性行时触发。
	"""
	lines = raw.splitlines()
	out: List[str] = []
	i = 0
	n = len(lines)
	while i < n:
		line = lines[i]
		m = _LISTEN_BLOCK_RE.match(line)
		if not m:
			out.append(line)
			i += 1
			continue
		block_indent = len(m.group(1))
		out.append(line)
		i += 1
		while i < n:
			cur = lines[i]
			stripped = cur.strip()
			cur_indent = len(cur) - len(cur.lstrip())
			# 退出 listen_groups 块
			if stripped and cur_indent <= block_indent and not stripped.startswith("-"):
				break
			sm = _SEQ_SCALAR_RE.match(cur)
			nxt = lines[i + 1] if i + 1 < n else ""
			nxt_stripped = nxt.strip()
			nxt_indent = len(nxt) - len(nxt.lstrip())
			# 仅当「裸标量列表项」的下一条紧跟着同级的 name/属性行时才判定为误写（避免空行误触发）
			if (
				sm
				and not sm.group(2).endswith(":")
				and ":" not in sm.group(2)
				and nxt_stripped
				and nxt_indent > cur_indent
				and not nxt_stripped.startswith("-")
				and _PROP_LINE_RE.match(nxt)
			):
				j = i + 1
				count = 0
				while j < n:
					p = lines[j]
					ps = p.strip()
					p_indent = len(p) - len(p.lstrip())
					if ps and p_indent > cur_indent and not ps.startswith("-") and _PROP_LINE_RE.match(p):
						count += 1
						j += 1
						continue
					break
				out.append(f"{sm.group(1)}- {sm.group(2)}:")
				for k in range(i + 1, i + 1 + count):
					out.append("  " + lines[k])
				i = i + 1 + count
				continue
			out.append(cur)
			i += 1
	return "\n".join(out) + ("\n" if raw.endswith("\n") else "")


def load_config(server: PluginServerInterface) -> Config:
	"""读取数据目录下 config.yml；不存在则生成带注释的默认配置。

	若已有配置缺少新版本新增的字段（如 max_reconnect_times），会自动补齐并写回文件。
	"""
	path = config_file_path(server)
	if not path.is_file():
		try:
			path.parent.mkdir(parents=True, exist_ok=True)
			path.write_text(build_default_yaml(), encoding="utf-8")
			server.logger.info(f"[Platinum] 已生成默认配置: {path}")
		except Exception as e:
			server.logger.error(f"[Platinum] 写入默认配置失败 {path}: {e}")

	# 自动补齐缺失字段（保留原文件已有注释与取值）
	try:
		raw = path.read_text(encoding="utf-8")
		# 兼容两种常见误写并修正为合法 YAML：
		# 1) `listen_groups: []` 后接块列表项  2) `- 群ID` 后换行写 `name:`（缺冒号）
		fixed = _fix_broken_listen_items(_fix_empty_flow_before_block(raw))
		if fixed != raw:
			path.write_text(fixed, encoding="utf-8")
			raw = fixed
			server.logger.info("[Platinum] 已修正 group 列表写法（去空[]/补群ID冒号）")
		_fill_missing_into_file(path, raw, server)
	except Exception as e:
		server.logger.warning(f"[Platinum] 补齐配置字段失败(忽略): {e}")

	try:
		data = _load_yaml(path.read_text(encoding="utf-8")) or {}
		if isinstance(data, dict):
			# 空块写法 `forward_groups:` / `listen_groups:` 解析为 None，归一成空列表
			for _k in ("forward_groups", "listen_groups"):
				if data.get(_k) is None:
					data[_k] = []
		# 兼容旧字段 debug_events -> debug
		if isinstance(data, dict) and "debug_events" in data:
			if "debug" not in data:
				data["debug"] = data.get("debug_events")
			data.pop("debug_events", None)
		cfg = Config.deserialize(data)
		server.logger.info(f"[Platinum] 配置已加载: {path}")
		return cfg
	except Exception as e:
		server.logger.error(f"[Platinum] 读取配置失败，使用内存默认值: {e}")
		return Config()


def _fill_missing(target: dict, reference: dict) -> bool:
	import copy
	changed = False
	for key, value in reference.items():
		if key not in target:
			target[key] = copy.deepcopy(value)
			changed = True
		else:
			cur = target.get(key)
			if isinstance(cur, dict) and isinstance(value, dict):
				if _fill_missing(cur, value):
					changed = True
	return changed


def _fill_missing_into_file(path: Path, raw: str, server: PluginServerInterface) -> None:
	if YAML is None:
		return
	yaml_rt = YAML(typ="rt")
	root = yaml_rt.load(StringIO(raw))
	if root is None:
		return
	if not isinstance(root, dict):
		return
	reference = Config().serialize()
	# group_names 已改为写在 listen_groups 各项下，不再单独生成到文件，避免重复/混淆
	reference.pop("group_names", None)
	# strip_color_codes / filter_case_sensitive 已固定为 True / False，不再写入配置文件
	reference.pop("strip_color_codes", None)
	reference.pop("filter_case_sensitive", None)
	# 旧 debug_events 迁移到 debug（避免重复出现两个开关）
	migrated = False
	if "debug_events" in root:
		if "debug" not in root:
			root["debug"] = root.get("debug_events")
		del root["debug_events"]
		migrated = True
	# 移除已固定/废弃的配置项（strip_color_codes 固定 true、filter_case_sensitive 固定忽略大小写）
	for obsolete in ("strip_color_codes", "filter_case_sensitive"):
		if obsolete in root:
			del root[obsolete]
			migrated = True
	# filter_words 为空（用户从未自定义）时填入新默认关键词
	if "filter_words" in root and isinstance(root["filter_words"], (list, tuple)) and len(root["filter_words"]) == 0:
		root["filter_words"] = list(Config().filter_words)
		migrated = True
	# 把 debug 摆到 enabled 之后的第二位（用户要求放最上面）
	if "debug" in root and "enabled" in root and hasattr(root, "insert"):
		keys = list(root.keys())
		if keys.index("debug") != 1:
			debug_val = root.pop("debug")
			root.insert(1, "debug", debug_val)
			migrated = True
	if _fill_missing(root, reference) or migrated:
		buf = StringIO()
		yaml_rt.dump(root, buf)
		path.write_text(buf.getvalue(), encoding="utf-8")
		server.logger.info(f"[Platinum] 已为配置补齐新增字段: {path}")


def resolve_token(token: str) -> str:
	"""令牌优先取配置；为空则回退环境变量。"""
	value = (token or "").strip()
	if value:
		return value
	return (os.environ.get(TOKEN_ENV_VAR) or "").strip()


def _clean_groups(values) -> List[str]:
	out: List[str] = []
	for v in values or []:
		if v is None:
			continue
		s = str(v).strip()
		if s:
			out.append(s)
	return out


def _coerce_name(value) -> Optional[str]:
	"""把一个候选值转成群显示名（支持 ``{name: x}`` 这种嵌套字典）。"""
	if value is None or isinstance(value, bool):
		return None
	if isinstance(value, dict):
		for key in ("name", "display", "映射群名", "映射名", "nick"):
			if value.get(key) not in (None, ""):
				return str(value.get(key)).strip() or None
		for v in value.values():
			if isinstance(v, str) and v.strip():
				return v.strip()
		return None
	s = str(value).strip()
	return s or None


def _first_present(mapping: Dict[Any, Any], keys) -> Any:
	for key in keys:
		if mapping.get(key) not in (None, ""):
			return mapping.get(key)
	return None


def _iter_group_entries(raw) -> Iterator[Tuple[str, Optional[str]]]:
	"""把各种群配置写法归一为 (群ID, 显示名或 None)。

	支持以下写法（可混用）：
	  - 裸标量列表:                 [ "123", 456 ]
	  - 名字在群ID下一级(嵌套映射): [ { ID: { name: 名称 } } ]
	  - 内联映射:                   [ { ID: 名称 } ]
	  - 显式字段:                   [ { id: ID, name: 名称 } ]
	  - 字典:                       { ID: 名称 }
	"""
	if raw is None:
		return
	if isinstance(raw, dict):
		for gid, value in raw.items():
			s = str(gid).strip()
			if s:
				yield s, _coerce_name(value)
		return
	if isinstance(raw, (list, tuple)):
		for item in raw:
			if item is None or isinstance(item, bool):
				continue
			if isinstance(item, (str, int, float)):
				s = str(item).strip()
				if s:
					yield s, None
				continue
			if isinstance(item, dict):
				gid = _first_present(item, ("id", "group", "group_id", "channel_id", "群id", "群ID", "群号"))
				if gid is not None:
					name = _coerce_name(_first_present(item, ("name", "display", "映射群名", "映射名", "nick")))
					yield str(gid).strip(), name
					continue
				if len(item) == 1:
					k, v = next(iter(item.items()))
					yield str(k).strip(), _coerce_name(v)
					continue
				for k, v in item.items():
					yield str(k).strip(), _coerce_name(v)
				continue
			s = str(item).strip()
			if s:
				yield s, None


def _split_groups(raw) -> Tuple[List[str], Dict[str, str]]:
	"""解析群列表 -> (有序去重的群ID列表, {群ID: 显示名})。"""
	ids: List[str] = []
	names: Dict[str, str] = {}
	for gid, name in _iter_group_entries(raw):
		if not gid:
			continue
		if gid not in ids:
			ids.append(gid)
		if name:
			names[gid] = name
	return ids, names


# 模块级单例，apply_config 原地更新，避免各模块持有过期引用
config = Config()


def apply_config(new: Config) -> None:
	config.enabled = bool(new.enabled)

	s = config.satori
	n = new.satori
	s.host = n.host
	s.port = int(n.port)
	s.token = resolve_token(n.token)
	s.platform = (n.platform or "").strip()
	s.self_id = str(n.self_id).strip() if n.self_id is not None else ""
	s.secure = bool(n.secure)
	s.reconnect_min_seconds = float(n.reconnect_min_seconds)
	s.reconnect_max_seconds = float(n.reconnect_max_seconds)
	try:
		s.max_reconnect_times = int(n.max_reconnect_times)
	except (TypeError, ValueError):
		s.max_reconnect_times = 10

	config.forward_game_to_group = bool(new.forward_game_to_group)
	config.forward_group_to_game = bool(new.forward_group_to_game)
	config.forward_join = bool(new.forward_join)
	config.forward_leave = bool(new.forward_leave)
	config.forward_death = bool(new.forward_death)

	# 群列表：forward_groups 只取群ID；listen_groups 同时解析出每个群的 name
	fwd_ids, _ = _split_groups(new.forward_groups)
	listen_ids, listen_names = _split_groups(new.listen_groups)
	legacy_names = _split_groups(new.group_names)[1]
	config.forward_groups = fwd_ids
	config.listen_groups = listen_ids
	merged_names = dict(legacy_names)
	merged_names.update(listen_names)  # listen_groups 内联的 name 优先
	config.group_names = merged_names
	config.group_to_game_prefix = new.group_to_game_prefix or ""
	config.only_when_players_online = bool(new.only_when_players_online)

	config.filter_words = _clean_groups(new.filter_words)
	# 固定忽略大小写
	config.filter_case_sensitive = False

	f = config.format
	nf = new.format
	f.game_to_group = nf.game_to_group
	f.group_to_game = nf.group_to_game
	f.join = nf.join
	f.leave = nf.leave
	f.death = nf.death

	# 固定去除 § 颜色符号
	config.strip_color_codes = True
	config.death_locale = new.death_locale or "zh_cn"
	config.debug = bool(new.debug)
