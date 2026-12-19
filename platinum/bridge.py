"""Bridge：把 MCDR 侧事件与 Satori 群消息互相转发。"""

from typing import List, Optional

from mcdreforged.api.all import Info, PluginServerInterface

from platinum import config as config_module
from platinum import utils


class Bridge:
	def __init__(self, server: PluginServerInterface):
		self.server = server
		self.cfg = config_module.config
		self.palladium = None
		self._group_name_cache = {}
		self._listen_group_ids = set()
		self._filter_words: list = []
		self._filter_words_lower: list = []

	# ---- 生命周期 ----
	def start(self) -> None:
		if not self.cfg.enabled:
			self.server.logger.info("[Platinum] enabled=false，插件不启用转发")
			return
		try:
			palladium_module = self.server.get_plugin_instance("palladium")
		except Exception as e:
			self.server.logger.error(f"[Platinum] 获取 Palladium API 失败: {e}")
			self.palladium = None
			return
		if palladium_module is None:
			self.server.logger.error(
				"[Platinum] 未找到 Palladium（钯）插件：请先安装 !!MCDR plugin install palladium，"
				"然后 !!MCDR reload plugin 重载本插件"
			)
			return
		try:
			self.palladium = palladium_module.get_api()
		except Exception as e:
			self.server.logger.error(f"[Platinum] Palladium 插件未提供 get_api(): {e}")
			self.palladium = None
			return
		if self.palladium is None:
			self.server.logger.error("[Platinum] Palladium API 尚未就绪，请重载 Platinum")
			return
		try:
			self.palladium.add_listener(self.on_satori_event)
		except Exception as e:
			self.server.logger.error(f"[Platinum] 注册 Satori 事件监听失败: {e}")
			self.palladium = None
			return
		self.server.logger.info("[Platinum] 已连接 Palladium API，等待 Satori 事件")
		self.apply_runtime_config()

	def apply_runtime_config(self) -> None:
		"""缓存热路径所需派生数据，避免每条消息重复构造。"""
		self._listen_group_ids = {str(g) for g in (self.cfg.listen_groups or [])}
		self._filter_words = [str(w) for w in (self.cfg.filter_words or []) if w]
		self._filter_words_lower = [str(w).lower() for w in (self.cfg.filter_words or []) if w]

	def stop(self) -> None:
		if self.palladium is not None:
			try:
				self.palladium.remove_listener(self.on_satori_event)
			except Exception:
				pass
			self.palladium = None
		self._group_name_cache.clear()

	# ================= Satori -> 游戏 =================
	def on_satori_event(self, event: dict) -> None:
		if not self.cfg.enabled:
			return
		etype = str(event.get("type", "")).replace("_", "-")
		if etype != "message-created":
			return

		message = event.get("message") or {}
		if not isinstance(message, dict):
			message = {}
		channel_id = utils.event_channel_id(event)
		guild_id = utils.event_guild_id(event)
		sender_name, sender_id = utils.event_sender(event)
		text = utils.message_to_text(message)
		in_listen = (channel_id in self._listen_group_ids) or (guild_id in self._listen_group_ids)
		if in_listen and self.palladium is not None and (channel_id or guild_id):
			self.palladium.prefetch_channel_name(str(channel_id or guild_id))
		verbose = bool(self.cfg.debug) or in_listen

		def log(reason: str) -> None:
			if verbose:
				self.server.logger.info(f"[Platinum] {reason}")

		if verbose:
			elems = [e.get("type") for e in (message.get("elements") or []) if isinstance(e, dict)]
			self.server.logger.info(
				f"[Platinum] 收到群消息 channel={channel_id} guild={guild_id} "
				f"sender={sender_name}({sender_id}) text={text[:60]!r} listen={self.cfg.listen_groups} elems={elems}"
			)

		if not self.cfg.forward_group_to_game:
			log("跳过：forward_group_to_game=false")
			return
		if self._is_self(sender_id):
			log("跳过：自身消息")
			return
		if not in_listen:
			log("跳过：不在 listen_groups")
			return
		if not text:
			log("跳过：消息文本为空")
			return

		# 转发前缀要求（群消息需以此开头，去掉后再转发）
		prefix = self.cfg.group_to_game_prefix or ""
		if prefix:
			if not text.startswith(prefix):
				log(f"跳过：缺少前缀 {prefix!r}")
				return
			text = text[len(prefix):].lstrip()
			if not text:
				log("跳过：去掉前缀后为空")
				return

		if self._is_filtered(text):
			log("跳过：命中过滤词")
			return

		# 仅当有玩家在线时才转发进游戏
		if self.cfg.only_when_players_online and not self._online_players():
			log("跳过：无玩家在线")
			return
		if not self.server.is_server_startup():
			log("跳过：MC 服务器未就绪")
			return

		group_name = self._resolve_group_name(event, channel_id, guild_id)
		sender_disp = utils.sanitize_display(sender_name)
		text_disp = utils.sanitize_display(text)
		out = utils.render(self.cfg.format.group_to_game, {
			"sender": sender_disp,
			"message": text_disp,
			"group": group_name,
			"player": sender_disp,
		})
		self.server.say(out)
		log(f"已转发进游戏: {out[:80]!r}")

	def _resolve_group_name(self, event, channel_id: Optional[str], guild_id: Optional[str]) -> str:
		gid = str(channel_id or guild_id or "")
		if not gid:
			return ""
		# 1) 配置里的手动映射优先
		if isinstance(self.cfg.group_names, dict):
			override = self.cfg.group_names.get(gid)
			if override:
				return utils.sanitize_display(str(override)) or gid
		# 2) 缓存
		if gid in self._group_name_cache:
			return self._group_name_cache[gid]
		# 3) 事件自带名称
		name = utils.event_group_name(event)
		if not name or name == gid:
			name = None
		# 4) 通过 channel.get 查询真实群名（失败则回退 id）
		if not name and self.palladium is not None:
			try:
				name = self.palladium.fetch_channel_name(gid)
			except Exception:
				name = None
		if name:
			clean = utils.sanitize_display(str(name)) or gid
			self._group_name_cache[gid] = clean
			return clean
		return gid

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
		content = info.content or ""
		# 过滤命令：/开头(MC命令) 与 !!开头(MCDR命令)都不转发到群
		if not content or content.startswith("/") or content.startswith("!!"):
			return
		player = info.player or "?"
		if self._is_filtered(content):
			return
		text = utils.strip_color(content) if self.cfg.strip_color_codes else content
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
	def _in_groups(self, candidates: List[Optional[str]], groups: List[str]) -> bool:
		wanted = {str(g) for g in groups}
		if not wanted:
			return False
		for c in candidates:
			if c is not None and str(c) in wanted:
				return True
		return False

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
