"""Bridge：把 MCDR 侧事件与 Satori 群消息互相转发。"""

from typing import List, Optional

from mcdreforged.api.all import Info, PluginServerInterface

from platinum import config as config_module
from platinum import utils
from platinum.satori import SatoriClient


class Bridge:
	def __init__(self, server: PluginServerInterface):
		self.server = server
		self.cfg = config_module.config
		self.client: Optional[SatoriClient] = None
		self._group_name_cache = {}

	# ---- 生命周期 ----
	def start(self) -> None:
		if not self.cfg.enabled:
			self.server.logger.info("[Platinum] enabled=false，插件不启用转发")
			return
		if not self.cfg.satori.token:
			self.server.logger.warning(
				"[Platinum] 未配置 Satori 令牌：请在 config.yml 的 satori.token 填写，"
				"或设置环境变量 PLATINUM_SATORI_TOKEN，否则无法连接"
			)
			return
		try:
			self.client = self._new_client()
			self.client.start()
		except Exception as e:
			self.server.logger.error(f"[Platinum] 启动 Satori 客户端失败: {e}")
			self.client = None

	def stop(self) -> None:
		if self.client is not None:
			try:
				self.client.stop()
			except Exception:
				pass
			self.client = None

	def restart(self) -> None:
		self.stop()
		self.start()

	def _new_client(self) -> SatoriClient:
		return SatoriClient(self.cfg.satori, self.on_satori_event, self.server.logger)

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
		in_listen = self._in_groups([channel_id, guild_id], self.cfg.listen_groups)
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
		if not name and self.client is not None:
			try:
				name = self.client.fetch_channel_name(gid)
			except Exception:
				name = None
		if name:
			clean = utils.sanitize_display(str(name)) or gid
			self._group_name_cache[gid] = clean
			return clean
		return gid

	def _is_self(self, sender_id: str) -> bool:
		if self.client is None:
			return False
		me = self.client.self_id
		return bool(me) and str(sender_id) == str(me)

	# ================= 游戏 -> Satori =================
	def on_info(self, server: PluginServerInterface, info: Info) -> None:
		if not self.cfg.enabled or not self.cfg.forward_game_to_group:
			return
		if not info.is_player:
			return
		content = info.content or ""
		if not content or content.startswith("/"):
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

	def on_player_left(self, server: PluginServerInterface, player: str, info: Info) -> None:
		if not self.cfg.enabled or not self.cfg.forward_leave:
			return
		out = utils.render(self.cfg.format.leave, {"player": player, "message": player})
		self._send_to_forward_groups(out)

	def on_player_death(self, server: PluginServerInterface, player: str, event: str, content) -> None:
		"""mg_events 的 PlayerDeathEvent: (server, player, event, content)。"""
		if not self.cfg.enabled or not self.cfg.forward_death:
			return
		raw = self._pick_death_text(content)
		text = utils.strip_color(raw) if (raw and self.cfg.strip_color_codes) else raw
		text = text or f"{player} 死了"
		if self._is_filtered(text):
			return
		out = utils.render(self.cfg.format.death, {"player": player, "message": text})
		self._send_to_forward_groups(out)

	def _pick_death_text(self, content) -> Optional[str]:
		items = content if isinstance(content, list) else []
		chosen = None
		for item in items:
			if utils.content_item_field(item, "locale") == self.cfg.death_locale:
				chosen = item
				break
		if chosen is None and items:
			chosen = items[0]
		if chosen is None:
			return None
		value = utils.content_item_field(chosen, "raw")
		return str(value) if value else None

	def _send_to_forward_groups(self, text: str) -> None:
		if self.client is None or not text:
			return
		if not getattr(self.client, "connected", False):
			# 尚未就绪（READY 前拿不到 platform/self_id），丢弃而非报错
			if self.cfg.debug:
				self.server.logger.info(f"[Platinum][debug] 未连接，丢弃 游戏->群 转发: {text[:80]!r}")
			return
		for group_id in self.cfg.forward_groups:
			self.client.send_message(group_id, text)

	# ================= 共用判断 =================
	def _in_groups(self, candidates: List[Optional[str]], groups: List[str]) -> bool:
		if not groups:
			return False
		wanted = {str(g) for g in groups}
		for c in candidates:
			if c is not None and str(c) in wanted:
				return True
		return False

	def _is_filtered(self, text: str) -> bool:
		words = self.cfg.filter_words or []
		if not words or not text:
			return False
		if self.cfg.filter_case_sensitive:
			return any(w and w in text for w in words)
		low = text.lower()
		return any(w and w.lower() in low for w in words)

	def _online_players(self) -> List[str]:
		try:
			api = self.server.get_plugin_instance("online_player_api")
			if api is None:
				return []
			return list(api.get_player_list() or [])
		except Exception:
			return []

	# ================= 命令用 =================
	def status_text(self) -> str:
		c = self.client
		stat = "已连接" if (c is not None and c.connected) else "未连接"
		if c is not None and getattr(c, "reconnect_exhausted", False):
			stat = "重连已停止（需重启插件）"
		me = f"{c.platform}/{c.self_id}" if c is not None else "?"
		return "\n".join([
			"§b[Platinum] §r运行状态",
			f"§7服务端: §f{getattr(c, 'http_base', '?') if c is not None else '?'}",
			f"§7连接: §f{stat}",
			f"§7平台/账号: §f{me}",
			f"§7转发群(游戏->群): §f{len(self.cfg.forward_groups)} 个 §7监听群(群->游戏): §f{len(self.cfg.listen_groups)} 个",
			f"§7在线玩家: §f{len(self._online_players())} 人",
		])
