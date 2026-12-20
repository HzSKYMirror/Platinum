"""Platinum（铂）—— MCDReforged 群服互联插件（Satori 客户端）。"""

from mcdreforged.api.all import MCDRPluginEvents, PluginServerInterface

from platinum import config as config_module
from platinum.bridge import Bridge

_bridge: "Bridge | None" = None


def on_load(server: PluginServerInterface, prev_module) -> None:
	global _bridge
	server.logger.info("铂 正在加载")

	loaded = config_module.load_config(server)
	config_module.apply_config(loaded)

	_bridge = Bridge(server)
	ready = _bridge.start()

	server.register_event_listener(MCDRPluginEvents.GENERAL_INFO, _bridge.on_info)
	server.register_event_listener(MCDRPluginEvents.PLAYER_JOINED, _bridge.on_player_joined)
	server.register_event_listener(MCDRPluginEvents.PLAYER_LEFT, _bridge.on_player_left)

	if not loaded.enabled:
		server.logger.info("铂 已禁用（enabled=false）")
	elif ready:
		server.logger.info("铂 准备就绪")
	else:
		server.logger.info("铂 已加载（转发未就绪）")


def on_unload(server: PluginServerInterface) -> None:
	global _bridge
	if _bridge is not None:
		_bridge.stop()
		_bridge = None
	server.logger.debug("铂 已卸载")
