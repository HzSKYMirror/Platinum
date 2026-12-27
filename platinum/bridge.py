"""Bridge：把 MCDR 侧事件与 Satori 群消息互相转发。"""

import queue
import threading
from typing import List, Optional

from mcdreforged.api.all import Info, PluginServerInterface

from platinum import config as config_module
from platinum import utils


class Bridge:
	def __init__(self, server: PluginServerInterface):
		self.server = server
		self.cfg = config_module.config
		self.palladium = None
		self._inbox: Optional[queue.Queue] = None
		self._listen_group_ids = set()
		self._filter_words: list = []
		self._filter_words_lower: list = []

	# ---- 生命周期 ----
	def start(self) -> bool:
		if not self.cfg.enabled:
			return False
		if self._inbox is not None:
			return True
		try:
			palladium_module = self.server.get_plugin_instance("palladium")
		except Exception as e:
			self.server.logger.error(f"获取 Palladium API 失败: {e}")
			self.palladium = None
			return False
		if palladium_module is None:
			self.server.logger.error(
				"未找到 Palladium（钯）插件：请先安装 !!MCDR plugin install palladium，"
				"然后 !!MCDR reload plugin 重载本插件"
			)
			return False
		try:
			self.palladium = palladium_module.get_api()
		except Exception as e:
			self.server.logger.error(f"Palladium 插件未提供 get_api(): {e}")
			self.palladium = None
			return False
		if self.palladium is None:
			self.server.logger.error("Palladium API 尚未就绪，请重载 Platinum")
			return False
		if not getattr(self.palladium, "available", True):
			self.server.logger.warning("Palladium 连接未启用，转发已暂停")
			self.palladium = None
			return False
		self.apply_runtime_config()
		self._inbox = queue.Queue(maxsize=256)
		try:
			self.palladium.add_listener(self.on_satori_event)
		except Exception as e:
			self.server.logger.error(f"注册 Satori 事件监听失败: {e}")
			self._inbox = None
			self.palladium = None
			return False
		threading.Thread(
			target=self._forward_loop, args=(self._inbox, self.palladium),
			name="Platinum-Forward", daemon=True,
		).start()
		log = self.server.logger.info if self.cfg.debug else self.server.logger.debug
		log("已连接 Palladium API，等待 Satori 事件")
		return True

	def apply_runtime_config(self) -> None:
		"""缓存热路径所需派生数据，避免每条消息重复构造。"""
		self._listen_group_ids = {str(g) for g in (self.cfg.listen_groups or [])}
		self._filter_words = [str(w) for w in (self.cfg.filter_words or []) if w]
		self._filter_words_lower = [str(w).lower() for w in (self.cfg.filter_words or []) if w]

	def stop(self) -> None:
		inbox, self._inbox = self._inbox, None
		if self.palladium is not None:
			try:
				self.palladium.remove_listener(self.on_satori_event)
			except Exception:
				pass
			self.palladium = None
		if inbox is not None:
			try:
				inbox.put_nowait(None)
			except queue.Full:
				pass  # A busy worker will see the detached inbox on its next iteration.

	# ================= Satori -> 游戏 =================
	def on_satori_event(self, event: dict) -> None:
		inbox = self._inbox
		if inbox is None or not self.cfg.enabled or not self.cfg.forward_group_to_game:
			return
		etype = str(event.get("type", "")).replace("_", "-")
		if etype != "message-created":
			return

		channel_id = utils.event_channel_id(event)
		guild_id = utils.event_guild_id(event)
		if self.cfg.debug:
			self.server.logger.info(f"收到群消息 channel={channel_id} guild={guild_id}")
		if channel_id not in self._listen_group_ids and guild_id not in self._listen_group_ids:
			return
		message = event.get("message")
		if not isinstance(message, dict):
			return
		sender_name, sender_id = utils.event_sender(event)
		login = event.get("login")
		user = login.get("user") if isinstance(login, dict) else None
		if self._is_self(sender_id) or (isinstance(user, dict) and sender_id and sender_id == str(user.get("id"))):
			return
		text = utils.sanitize_display(utils.message_to_text(message))
		if not text:
			return

		# 转发前缀要求（群消息需以此开头，去掉后再转发）
		prefix = self.cfg.group_to_game_prefix or ""
		if prefix:
			if not text.startswith(prefix):
				return
			text = text[len(prefix):].lstrip()

		if not text or self._is_filtered(text) or not self.server.is_server_startup():
			return
		if self.cfg.only_when_players_online and not self._online_players():
			return
		try:
			inbox.put_nowait((channel_id, guild_id, utils.event_group_name(event), sender_name, text))
		except queue.Full:
			self.server.logger.warning("群消息转发队列已满，跳过本条消息")

	def _forward_loop(self, inbox: queue.Queue, api) -> None:
		# channel.get may wait for HTTP. Keep it off the WebSocket thread and preserve order.
		while self._inbox is inbox:
			item = inbox.get()
			if item is None or self._inbox is not inbox:
				break
			channel_id, guild_id, name, sender, text = item
			try:
				group = self._resolve_group_name(api, channel_id, guild_id, name)
				if self._inbox is not inbox or not self.server.is_server_startup():
					continue
				if self.cfg.only_when_players_online and not self._online_players():
					continue
				sender = utils.sanitize_display(sender) or "未知"
				out = utils.render(self.cfg.format.group_to_game, {
					"sender": sender, "player": sender, "message": text, "group": group,
				})
				self.server.say(out)
			except Exception as e:
				self.server.logger.warning(f"群消息转发失败: {type(e).__name__}")

	def _resolve_group_name(self, api, channel_id: Optional[str], guild_id: Optional[str], name: str) -> str:
		gid = channel_id or guild_id or ""
		if isinstance(self.cfg.group_names, dict):
			override = self.cfg.group_names.get(channel_id) or self.cfg.group_names.get(guild_id)
			if override:
				return utils.sanitize_display(override) or gid
		if not name or name in (channel_id, guild_id):
			try:
				name = api.fetch_channel_name(gid)
			except Exception:
				name = None
		return utils.sanitize_display(name) or utils.sanitize_display(gid)

	def _is_self(self, sender_id: str) -> bool:
		if self.palladium is None:
			return False
		me = self.palladium.self_id
		return bool(me) and str(sender_id) == str(me)

	# ================= 游戏 -> Satori =================
	def on_info(self, server: PluginServerInterface, info: Info) -> None:
		if not self.cfg.enabled or not self.cfg.forward_game_to_group:
			return
		if not info.is_player:
			return
		text = utils.sanitize_display(info.content)
		if not text or text.startswith(("/", "!!")) or self._is_filtered(text):
			return
		player = info.player or "?"
		out = utils.render(self.cfg.format.game_to_group, {"player": player, "message": text})
		self._send_to_forward_groups(out)

	def on_player_joined(self, server: PluginServerInterface, player: str, info: Info) -> None:
		if not self.cfg.enabled or not self.cfg.forward_join:
			return
		out = utils.render(self.cfg.format.join, {"player": player, "message": player})
		self._send_to_forward_groups(out)

	def on_player_left(self, server: PluginServerInterface, player: str) -> None:
		if not self.cfg.enabled or not self.cfg.forward_leave:
			return
		out = utils.render(self.cfg.format.leave, {"player": player, "message": player})
		self._send_to_forward_groups(out)

	def _send_to_forward_groups(self, text: str) -> None:
		if self.palladium is None or not text:
			return
		for group_id in self.cfg.forward_groups:
			self.palladium.send_message(group_id, text)

	# ================= 共用判断 =================
	def _is_filtered(self, text: str) -> bool:
		if not self._filter_words_lower or not text:
			return False
		if self.cfg.filter_case_sensitive:
			return any(word in text for word in self._filter_words)
		low = text.lower()
		return any(word in low for word in self._filter_words_lower)

	def _online_players(self) -> List[str]:
		try:
			api = self.server.get_plugin_instance("online_player_api")
			if api is None:
				return []
			return list(api.get_player_list() or [])
		except Exception:
			return []
