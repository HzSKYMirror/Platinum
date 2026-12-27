"""纯逻辑测试：不依赖 MCDR 运行时，直接 python3 tests/test_pure.py 运行。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from platinum import utils
from platinum import config as cfgmod
from platinum.config import build_default_yaml


def test_utils():
	assert utils.strip_color("§6hi§r there") == "hi there"
	assert utils.render("[{a}] {b} {x}", {"a": "A", "b": "B"}) == "[A] B {x}"
	assert utils.strip_satori_tags("<b>hi</b> &amp; bye") == "hi & bye"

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
	assert data["enabled"] is True
	assert "forward_groups" in data
	assert data["format"]["group_to_game"]
	assert "satori" not in data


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
	assert "satori" not in data
	# 新默认值
	assert data["group_to_game_prefix"] == ""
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

	fake_logger = SimpleNamespace(debug=lambda *a: None, info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None)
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


def test_send_via_palladium_api():
	# Platinum 只通过 Palladium API 发消息；连接、断连重由 Palladium 负责。
	from types import SimpleNamespace
	from platinum.bridge import Bridge

	cfgmod.config.enabled = True
	cfgmod.config.forward_groups = ["G1"]
	cfgmod.config.debug = False
	fake_logger = SimpleNamespace(debug=lambda *a: None, info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None)
	bridge = Bridge(SimpleNamespace(logger=fake_logger))

	class FakePalladium:
		def __init__(self):
			self.sent = []

		def send_message(self, gid, text):
			self.sent.append((gid, text))

	p = FakePalladium()
	bridge.palladium = p
	bridge._send_to_forward_groups("hi")
	assert p.sent == [("G1", "hi")], p.sent


def test_bridge_uses_get_plugin_instance_then_get_api():
	# MCDR 的 get_plugin_instance 返回插件入口模块；Palladium 模块通过 get_api() 暴露 PalladiumAPI。
	from types import SimpleNamespace
	from platinum.bridge import Bridge

	cfgmod.config.enabled = True
	fake_logger = SimpleNamespace(debug=lambda *a: None, info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None)
	server = SimpleNamespace(logger=fake_logger)

	class FakeAPI:
		def __init__(self):
			self.listener = None
		def add_listener(self, cb): self.listener = cb
		def remove_listener(self, cb):
			if self.listener == cb: self.listener = None

	api = FakeAPI()
	module = SimpleNamespace(get_api=lambda: api)
	server.get_plugin_instance = lambda pid: module if pid == "palladium" else None
	bridge = Bridge(server)
	bridge.start()
	assert bridge.palladium is api
	assert api.listener == bridge.on_satori_event
	bridge.stop()
	assert api.listener is None

	# Palladium 缺失时应安全退出，不抛异常
	server.get_plugin_instance = lambda pid: None
	bridge2 = Bridge(server)
	bridge2.start()
	assert bridge2.palladium is None


def test_runtime_cache():
	# 派生缓存：热路径不再每条消息重复构造 set / 小写词表
	from types import SimpleNamespace
	from platinum.bridge import Bridge

	cfgmod.config.enabled = True
	cfgmod.config.listen_groups = ["G1", "G2"]
	cfgmod.config.filter_words = ["fuck", "操"]
	cfgmod.config.filter_case_sensitive = False
	fake_logger = SimpleNamespace(debug=lambda *a: None, info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None)
	bridge = Bridge(SimpleNamespace(logger=fake_logger))
	bridge.apply_runtime_config()
	assert bridge._listen_group_ids == {"G1", "G2"}
	assert bridge._filter_words_lower == ["fuck", "操"]
	assert bridge._is_filtered("FUCK you") is True


def test_load_mapping_and_empty_filter():
	from pathlib import Path
	from tempfile import TemporaryDirectory
	from unittest.mock import Mock

	with TemporaryDirectory() as folder:
		server = Mock()
		server.get_data_folder.return_value = folder
		path = Path(folder, "config.yml")
		path.write_text('listen_groups: {42: "大厅"}\nforward_groups: [42, "42"]\nfilter_words: []\n', encoding="utf-8")
		for _ in range(2):
			cfgmod.apply_config(cfgmod.load_config(server))
			assert cfgmod.config.forward_groups == cfgmod.config.listen_groups == ["42"]
			assert cfgmod.config.group_names == {"42": "大厅"}
			assert cfgmod.config.filter_words == []


def test_bridge_event_filter_and_order():
	import queue
	import threading
	from unittest.mock import Mock
	from platinum.bridge import Bridge

	cfgmod.apply_config(cfgmod.Config.deserialize({
		"listen_groups": [{"G": {"name": "大厅"}}, "B"],
		"filter_words": ["blocked"], "group_to_game_prefix": "#",
	}))
	server = Mock()
	api = Mock(self_id="bot")
	server.get_plugin_instance.return_value.get_api.return_value = api
	server.get_plugin_instance.return_value.get_player_list.return_value = ["Steve"]
	server.is_server_startup.return_value = True
	outputs = queue.Queue()
	server.say.side_effect = outputs.put
	bridge = Bridge(server)
	assert bridge.start()
	caller = threading.get_ident()
	lookups = []

	def lookup(gid):
		lookups.append((gid, threading.get_ident()))
		return "查询群"

	api.fetch_channel_name.side_effect = lookup

	def receive(content, sender="alice", guild="G", channel="C"):
		bridge.on_satori_event({
			"type": "message-created", "channel": {"id": channel}, "guild": {"id": guild},
			"login": {"user": {"id": "other-bot"}}, "user": {"id": sender},
			"message": {"user": {"name": "§1Alice"}, "channel": {}, "content": content},
		})

	try:
		receive("no prefix")
		receive("#bl§1O\u200bCKED")
		receive("#hi", sender="bot")
		receive("#hi", sender="other-bot")
		receive("#hi", guild="unknown")
		server.get_plugin_instance.return_value.get_player_list.return_value = []
		receive("#offline")
		server.get_plugin_instance.return_value.get_player_list.return_value = ["Steve"]
		receive("# §ahi")
		receive("# second", guild="B", channel="B")
		assert outputs.get(timeout=2) == "[大厅] Alice: hi"
		assert outputs.get(timeout=2) == "[查询群] Alice: second"
		assert len(lookups) == 1 and lookups[0][0] == "B" and lookups[0][1] != caller
	finally:
		bridge.stop()
	assert bridge._inbox is None


def test_commands_and_filters_after_cleanup():
	from unittest.mock import Mock
	from platinum.bridge import Bridge

	cfgmod.apply_config(cfgmod.Config.deserialize({"filter_words": ["blocked"], "forward_groups": ["G"]}))
	bridge = Bridge(Mock())
	bridge.apply_runtime_config()
	bridge.palladium = Mock()
	for content in (" §a!!help", "\u200b/log", "bl§focked", "§a", "§bhello"):
		bridge.on_info(bridge.server, Mock(content=content, is_player=True, player="Steve"))
	bridge.palladium.send_message.assert_called_once_with("G", "<Steve> hello")


if __name__ == "__main__":
	test_load_mapping_and_empty_filter()
	test_bridge_event_filter_and_order()
	test_commands_and_filters_after_cleanup()
	test_utils()
	test_default_yaml()
	test_new_defaults()
	test_group_coercion()
	test_listen_group_names()
	test_fix_broken_listen_items()
	test_fix_empty_flow_before_block()
	test_info_command_filter()
	test_event_signatures()
	test_send_via_palladium_api()
	test_bridge_uses_get_plugin_instance_then_get_api()
	test_runtime_cache()
	print("all pure tests passed")
