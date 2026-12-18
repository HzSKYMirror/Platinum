"""纯逻辑测试：不依赖 MCDR 运行时，直接 python3 tests/test_pure.py 运行。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from platinum import utils
from platinum import config as cfgmod
from platinum.config import build_default_yaml
from platinum.compat import SystemChatNormalizer


def test_utils():
	assert utils.strip_color("§6hi§r there") == "hi there"
	assert utils.render("[{a}] {b} {x}", {"a": "A", "b": "B"}) == "[A] B {x}"
	assert utils.strip_satori_tags("<b>hi</b> &amp; bye") == "hi & bye"
	# Satori content 是 XML：< > & 必须转义，否则 <Bingo-玩家> 会被当标签吞掉
	assert utils.escape_satori_text("<Bingo-Alice> hi & <3") == "&lt;Bingo-Alice&gt; hi &amp; &lt;3"
	assert utils.escape_satori_text("") == ""
	assert utils.escape_satori_text("普通中文 emoji 🟢 不受影响") == "普通中文 emoji 🟢 不受影响"

	msg = {
		"elements": [
			{"type": "at", "attrs": {"id": "1", "name": "小明"}},
			{"type": "text", "attrs": {"content": " 你好"}},
			{"type": "img", "attrs": {"src": "x"}},
		]
	}
	assert utils.message_to_text(msg) == "@小明 你好[图片]"

	ev = {
		"message": {
			"channel": {"id": "222"},
			"guild": {"id": "222", "name": "群222"},
			"member": {"nick": "群友A", "user": {"id": "444", "name": "A"}},
		}
	}
	assert utils.event_channel_id(ev) == "222"
	assert utils.event_guild_id(ev) == "222"
	assert utils.event_group_name(ev) == "群222"
	assert utils.event_sender(ev) == ("群友A", "444")


def test_default_yaml():
	text = build_default_yaml()
	from io import StringIO
	from ruamel.yaml import YAML

	data = YAML(typ="safe").load(StringIO(text))
	assert data["satori"]["port"] == 5600
	assert data["enabled"] is True
	assert "forward_groups" in data
	assert data["format"]["group_to_game"]


def test_new_defaults():
	text = build_default_yaml()
	from io import StringIO
	from ruamel.yaml import YAML

	data = YAML(typ="safe").load(StringIO(text))
	# debug 移到最上面（enabled 之后），旧 debug_events 不再出现
	top_keys = list(data.keys())
	assert top_keys[0] == "enabled"
	assert top_keys[1] == "debug"
	assert "debug_events" not in data
	# 固定项不再写入配置
	assert "strip_color_codes" not in data
	assert "filter_case_sensitive" not in data
	assert "group_names" not in data
	# 新默认值
	assert data["group_to_game_prefix"] == ""
	assert data["satori"]["max_reconnect_times"] == 10
	assert data["format"]["game_to_group"] == "<{player}> {message}"
	assert data["format"]["join"] == "🟢 {player} 加入了艾欧尼亚"
	assert data["format"]["leave"] == "🔴 {player} 转投了诺克萨斯"
	assert data["filter_words"] == ["fuck", "操", "shit", "台湾"]
	# 默认模板不再使用 [] 写法（改用空块写法）
	assert "forward_groups: []" not in text
	assert "listen_groups: []" not in text

	# apply_config 强制固定项，即使旧配置里写成相反也忽略
	cfg = cfgmod.Config.deserialize({
		"strip_color_codes": False,
		"filter_case_sensitive": True,
		"debug": True,
	})
	cfgmod.apply_config(cfg)
	assert cfgmod.config.strip_color_codes is True
	assert cfgmod.config.filter_case_sensitive is False
	assert cfgmod.config.debug is True
	assert cfgmod.config.group_to_game_prefix == ""


def test_group_coercion():
	# 用户把群号填成裸数字(int) 也应可用，运行时统一转字符串
	cfg = cfgmod.Config.deserialize({"forward_groups": [123456789, "987"], "listen_groups": [42]})
	cfgmod.apply_config(cfg)
	assert cfgmod.config.forward_groups == ["123456789", "987"]
	assert cfgmod.config.listen_groups == ["42"]
	assert all(isinstance(x, str) for x in cfgmod.config.forward_groups)


def test_listen_group_names():
	# name 直接写在 listen_groups 每个群项下（合法嵌套写法），不再有独立 group_names 段
	text = build_default_yaml()
	assert "group_names" not in text

	cfg = cfgmod.Config.deserialize({
		"forward_groups": ["123"],
		"listen_groups": [
			{"FDEE23093075EAC19160F1E8378E61CD": {"name": "云镜之端"}},
			"987654321",
			{"111": "内联名"},
			{"id": "222", "name": "显式名"},
		],
	})
	cfgmod.apply_config(cfg)
	assert cfgmod.config.listen_groups == [
		"FDEE23093075EAC19160F1E8378E61CD", "987654321", "111", "222",
	]
	assert cfgmod.config.group_names == {
		"FDEE23093075EAC19160F1E8378E61CD": "云镜之端",
		"111": "内联名",
		"222": "显式名",
	}
	assert cfgmod.config.forward_groups == ["123"]


def test_fix_broken_listen_items():
	# 用户误写：群ID后缺冒号，下一行缩进写 name: -> 应被自动修正为合法 YAML
	broken = (
		"listen_groups:\n"
		"  - FDEE23093075EAC19160F1E8378E61CD\n"
		"    name: 云镜之端\n"
		"forward_groups: []\n"
	)
	fixed = cfgmod._fix_broken_listen_items(broken)
	data = cfgmod._load_yaml(fixed)
	ids, names = cfgmod._split_groups(data["listen_groups"])
	assert ids == ["FDEE23093075EAC19160F1E8378E61CD"]
	assert names == {"FDEE23093075EAC19160F1E8378E61CD": "云镜之端"}

	# 已合法写法不应被改动
	ok = (
		"listen_groups:\n"
		"  - FDEE23093075EAC19160F1E8378E61CD:\n"
		"      name: \"云镜之端\"\n"
	)
	assert cfgmod._fix_broken_listen_items(ok) == ok

	# 空行分隔的多个裸群ID 不应被误改（避免把标量项变成 mapping）
	items_blank = 'listen_groups:\n  - "111"\n\n  - "222"\n'
	assert cfgmod._fix_broken_listen_items(items_blank) == items_blank


def test_fix_empty_flow_before_block():
	# `listen_groups: []` 后又跟块列表项 -> 非法 YAML，应自动去掉 []
	raw = (
		"listen_groups: []\n"
		"  - FDEE23093075EAC19160F1E8378E61CD:\n"
		"      name: \"云镜之端\"\n"
		"forward_groups: []\n"
		"group_to_game_prefix: \"\"\n"
	)
	fixed = cfgmod._fix_empty_flow_before_block(raw)
	data = cfgmod._load_yaml(fixed)  # 修正后必须能解析
	ids, names = cfgmod._split_groups(data["listen_groups"])
	assert ids == ["FDEE23093075EAC19160F1E8378E61CD"], ids
	assert names == {"FDEE23093075EAC19160F1E8378E61CD": "云镜之端"}
	# forward_groups 本就没有块项，去掉 [] 后为空（None）
	assert data["forward_groups"] in (None, [])
	# 即使 `forward_groups: []` 后面没有块项，也应把 [] 去掉（改为空块写法）
	raw2 = "forward_groups: []\ngroup_to_game_prefix: \"\"\n"
	assert cfgmod._fix_empty_flow_before_block(raw2) == "forward_groups:\ngroup_to_game_prefix: \"\"\n"


def test_info_command_filter():
	# 玩家聊天里的 / 命令与 !! MCDR 命令不应转发到群
	from types import SimpleNamespace
	from platinum.bridge import Bridge

	cfgmod.config.enabled = True
	cfgmod.config.forward_game_to_group = True
	cfgmod.config.filter_words = []
	cfgmod.config.format.game_to_group = "<{player}> {message}"

	fake_logger = SimpleNamespace(info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None)
	bridge = Bridge(SimpleNamespace(logger=fake_logger))
	sent = []
	bridge._send_to_forward_groups = lambda text: sent.append(text)

	def info(content, is_player=True):
		return SimpleNamespace(is_player=is_player, content=content, player="Alice")

	bridge.on_info(bridge.server, info("!!MCDR reload"))   # MCDR 命令 -> 跳过
	bridge.on_info(bridge.server, info("/tp Alice 0 0"))   # MC 命令 -> 跳过
	bridge.on_info(bridge.server, info("hello world"))     # 普通聊天 -> 转发
	bridge.on_info(bridge.server, info("hi from server", is_player=False))  # 非玩家 -> 跳过
	assert sent == ["<Alice> hello world"], sent


def test_event_signatures():
	# 事件回调参数必须与 MCDR 派发一致：PLAYER_LEFT 只派发 (player,)，
	# 即回调 (server, player)，没有 info；PLAYER_JOINED 才带 info。
	import inspect
	from platinum.bridge import Bridge

	def arity(fn):
		params = list(inspect.signature(fn).parameters.values())
		# 去掉 self
		return len([p for p in params if p.name != "self"])

	assert arity(Bridge.on_info) == 2            # (server, info)
	assert arity(Bridge.on_player_joined) == 3   # (server, player, info)
	assert arity(Bridge.on_player_left) == 2      # (server, player)  <-- 关键
	assert arity(Bridge.on_player_death) == 4     # (server, player, event, content)


def test_death_forward():
	# 用与 mg_events 一致的 Serializable 结构（EventContent.locale/raw）模拟死亡事件，
	# 验证能按 death_locale 取到正确文案并转发到群。
	from types import SimpleNamespace
	from mcdreforged.api.all import Serializable
	from platinum.bridge import Bridge

	class EventContent(Serializable):
		locale: str
		raw: str

	class DeathContent(EventContent):
		killer: str
		weapon: str

	cfgmod.config.enabled = True
	cfgmod.config.forward_death = True
	cfgmod.config.filter_words = []
	cfgmod.config.strip_color_codes = True
	cfgmod.config.death_locale = "zh_cn"
	cfgmod.config.format.death = "💀 {message}"
	cfgmod.config.debug = False

	fake_logger = SimpleNamespace(info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None)
	bridge = Bridge(SimpleNamespace(logger=fake_logger))
	sent = []
	bridge._send_to_forward_groups = lambda text: sent.append(text)

	def dc(locale, raw):
		c = DeathContent()
		c.locale = locale
		c.raw = raw
		c.killer = None
		c.weapon = None
		return c

	# 正常：zh_cn 命中
	bridge.on_player_death(bridge.server, "Steve", "death.attack.mob", [
		dc("zh_cn", "Steve被僵尸杀死了"), dc("en_us", "Steve was slain by Zombie"),
	])
	assert sent == ["💀 Steve被僵尸杀死了"], sent

	# 无 zh_cn 时回退首个；空 content 时用兜底文案
	sent.clear()
	bridge.on_player_death(bridge.server, "Steve", "death.attack.mob", [dc("en_us", "Steve was slain")])
	assert sent == ["💀 Steve was slain"], sent
	sent.clear()
	bridge.on_player_death(bridge.server, "Steve", "death.attack.mob", [])
	assert sent == ["💀 Steve 死了"], sent

	# 关闭开关后不转发
	sent.clear()
	cfgmod.config.forward_death = False
	bridge.on_player_death(bridge.server, "Steve", "k", [dc("zh_cn", "x")])
	assert sent == [], sent
	cfgmod.config.forward_death = True


def test_send_when_ws_temporarily_disconnected():
	# 已登录过（缓存 platform/self_id）后，即使 WS 瞬时断连，也应照常走 HTTP 发送，避免死亡等消息被丢。
	from types import SimpleNamespace
	from platinum.bridge import Bridge

	cfgmod.config.enabled = True
	cfgmod.config.forward_groups = ["G1"]
	cfgmod.config.debug = False
	fake_logger = SimpleNamespace(info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None)
	bridge = Bridge(SimpleNamespace(logger=fake_logger))

	class FakeClient:
		def __init__(self, platform, self_id):
			self.connected = False
			self._platform = platform
			self._self_id = self_id
			self.sent = []

		@property
		def platform(self):
			return self._platform

		@property
		def self_id(self):
			return self._self_id

		def send_message(self, gid, text):
			self.sent.append((gid, text))

	# 已登录过 -> 断连也应发送
	c1 = FakeClient("qq", "123")
	bridge.client = c1
	bridge._send_to_forward_groups("hi")
	assert c1.sent == [("G1", "hi")], c1.sent

	# 从未登录 -> 丢弃
	c2 = FakeClient(None, None)
	bridge.client = c2
	bridge._send_to_forward_groups("hi")
	assert c2.sent == [], c2.sent


def test_system_chat_normalizer():
	# MC 26.3+ 会给系统广播加 `System chat:` 前缀，剥离后 mg_events 才能解析死亡消息；
	# 加入/离开行不能动，避免 MCDR core 重复触发 PLAYER_JOINED / PLAYER_LEFT。
	from types import SimpleNamespace

	f = SystemChatNormalizer()

	def run(content):
		info = SimpleNamespace(content=content)
		f.filter_server_info(info)
		return info.content

	# 死亡行：剥离前缀（此处 mg_events 未安装，走退化路径：非加入/离开即剥离）
	assert run("System chat: chenaiya was slain by Ximuwuyan") == "chenaiya was slain by Ximuwuyan"
	assert run("System chat: Steve drowned") == "Steve drowned"
	# 加入/离开行：保持不变
	assert run("System chat: Steve joined the game") == "System chat: Steve joined the game"
	assert run("System chat: Steve left the game") == "System chat: Steve left the game"
	# 无前缀行：不变
	assert run("chenaiya was slain by Ximuwuyan") == "chenaiya was slain by Ximuwuyan"
	# 只有前缀无正文：不变
	assert run("System chat:") == "System chat:"


def test_death_dedupe():
	# 2 秒内相同死亡文本只转发一次（防止服务端同时输出原文与 System chat 两条导致重复）
	from types import SimpleNamespace
	from platinum.bridge import Bridge

	cfgmod.config.enabled = True
	cfgmod.config.forward_death = True
	cfgmod.config.filter_words = []
	cfgmod.config.strip_color_codes = True
	cfgmod.config.death_locale = "zh_cn"
	cfgmod.config.format.death = "💀 {message}"
	cfgmod.config.debug = False

	fake_logger = SimpleNamespace(info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None)
	bridge = Bridge(SimpleNamespace(logger=fake_logger))
	sent = []
	bridge._send_to_forward_groups = lambda text: sent.append(text)

	class DC:
		def __init__(self, locale, raw):
			self.locale = locale
			self.raw = raw

	bridge.on_player_death(bridge.server, "Steve", "k", [DC("zh_cn", "Steve被僵尸杀死了")])
	assert sent == ["💀 Steve被僵尸杀死了"], sent
	bridge.on_player_death(bridge.server, "Steve", "k", [DC("zh_cn", "Steve被僵尸杀死了")])
	assert sent == ["💀 Steve被僵尸杀死了"], sent  # 第二次被去重


if __name__ == "__main__":
	test_utils()
	test_default_yaml()
	test_new_defaults()
	test_group_coercion()
	test_listen_group_names()
	test_fix_broken_listen_items()
	test_fix_empty_flow_before_block()
	test_info_command_filter()
	test_event_signatures()
	test_death_forward()
	test_send_when_ws_temporarily_disconnected()
	test_system_chat_normalizer()
	test_death_dedupe()
	print("all pure tests passed")
