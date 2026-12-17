"""Platinum（铂）—— MCDReforged 群服互联插件（Satori 客户端）。"""

from mcdreforged.api.all import MCDRPluginEvents, PluginServerInterface

from platinum import config as config_module
from platinum.bridge import Bridge

_bridge: "Bridge | None" = None


def on_load(server: PluginServerInterface, prev_module) -> None:
	global _bridge
	server.logger.info("[Platinum] 正在加载 铂 ...")

	loaded = config_module.load_config(server)
	config_module.apply_config(loaded)

	_bridge = Bridge(server)
	_bridge.start()

	server.register_event_listener(MCDRPluginEvents.GENERAL_INFO, _bridge.on_info)
	server.register_event_listener(MCDRPluginEvents.PLAYER_JOINED, _bridge.on_player_joined)
	server.register_event_listener(MCDRPluginEvents.PLAYER_LEFT, _bridge.on_player_left)
	# mg_events 提供的死亡事件（字符串事件 id，未安装该插件时注册也安全）
	server.register_event_listener("PlayerDeathEvent", _bridge.on_player_death)

	server.logger.info("[Platinum] 铂 已加载")


def on_unload(server: PluginServerInterface) -> None:
	global _bridge
	if _bridge is not None:
		_bridge.stop()
		_bridge = None
	server.logger.info("[Platinum] 铂 已卸载")
