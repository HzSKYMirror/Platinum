"""Satori 客户端（仅作为客户端）。

- 通过 WebSocket 连接 ``/v1/events``，发送 ``op:3 IDENTIFY`` 鉴权，
  收到 ``op:4 READY`` 即为就绪（含 logins 列表），``op:0 EVENT`` 为事件，
  ``op:1 PING`` 需回 ``op:2 PONG``。
- 发送消息走 HTTP ``POST /v1/message.create``，需带
  ``Authorization`` + ``Satori-Platform`` + ``Satori-User-ID`` 头。
- 收发分别运行在独立线程，发送用队列解耦，避免阻塞 MCDR 主线程。
"""

import json
import queue
import threading
from typing import Callable, List, Optional

import requests

from platinum import utils

try:
	import websocket  # websocket-client
except ImportError:  # pragma: no cover
	websocket = None  # type: ignore


class SatoriError(RuntimeError):
	pass


class SatoriClient:
	def __init__(self, settings, on_event: Callable[[dict], None], logger):
		self.settings = settings
		self.on_event = on_event
		self.logger = logger
		self._stop = threading.Event()
		self._recv_thread: Optional[threading.Thread] = None
		self._send_thread: Optional[threading.Thread] = None
		self._out_queue: "queue.Queue" = queue.Queue()
		self._ws = None
		self._session: Optional[requests.Session] = None
		self.connected = False
		self.logins: List[dict] = []
		self._platform: Optional[str] = None
		self._self_id: Optional[str] = None
		# 连续重连失败达到上限后置 True：不再重连，需重启插件
		self.reconnect_exhausted = False

	# ---- URL ----
	@property
	def http_base(self) -> str:
		scheme = "https" if self.settings.secure else "http"
		return f"{scheme}://{self.settings.host}:{self.settings.port}"

	@property
	def ws_url(self) -> str:
		scheme = "wss" if self.settings.secure else "ws"
		return f"{scheme}://{self.settings.host}:{self.settings.port}/v1/events"

	# ---- 有效身份 ----
	@property
	def platform(self) -> Optional[str]:
		return self._platform or (self.settings.platform or None)

	@property
	def self_id(self) -> Optional[str]:
		if self._self_id:
			return self._self_id
		return str(self.settings.self_id) if self.settings.self_id else None

	def _apply_login(self) -> None:
		# 配置里显式给了就用配置；否则用 READY 的第一个登录账号
		if self.settings.platform and self.settings.self_id:
			self._platform = str(self.settings.platform)
			self._self_id = str(self.settings.self_id)
			return
		if self.logins:
			first = self.logins[0]
			platform = first.get("platform")
			user = first.get("user") or {}
			uid = user.get("id")
			if platform:
				self._platform = str(platform)
			if uid is not None:
				self._self_id = str(uid)

	# ---- 生命周期 ----
	def start(self) -> None:
		if websocket is None:
			raise SatoriError("缺少依赖 websocket-client，请先 pip install websocket-client")
		self._stop.clear()
		self.reconnect_exhausted = False
		self._session = requests.Session()
		self._send_thread = threading.Thread(target=self._send_loop, name="Platinum-HTTP", daemon=True)
		self._send_thread.start()
		self._recv_thread = threading.Thread(target=self._recv_loop, name="Platinum-WS", daemon=True)
		self._recv_thread.start()

	def stop(self) -> None:
		self._stop.set()
		try:
			if self._ws is not None:
				self._ws.close()
		except Exception:
			pass
		self._out_queue.put(None)

	# ---- 接收线程 ----
	def _recv_loop(self) -> None:
		backoff = max(0.5, float(self.settings.reconnect_min_seconds or 1.0))
		max_backoff = max(backoff, float(self.settings.reconnect_max_seconds or 30.0))
		try:
			max_attempts = int(self.settings.max_reconnect_times)
		except (TypeError, ValueError):
			max_attempts = 10
		failures = 0  # 连续「未成功建立会话」的失败次数
		while not self._stop.is_set():
			error: Optional[Exception] = None
			try:
				self._connect_once()
			except Exception as e:
				error = e
			had_session = self.connected
			self.connected = False
			if self._stop.is_set():
				break
			if error is not None:
				self.logger.warning(f"[Platinum] Satori 连接断开/异常: {error}")
			if had_session:
				# 成功建立过会话后断开，属正常重连：重置失败计数与退避
				failures = 0
				backoff = max(0.5, float(self.settings.reconnect_min_seconds or 1.0))
			else:
				# 连会话都没建立起来：累计连续失败次数
				failures += 1
				if max_attempts > 0 and failures >= max_attempts:
					self.reconnect_exhausted = True
					self.logger.error(
						f"[Platinum] 连续重连失败已达上限 {max_attempts} 次，已停止重连；"
						f"请检查 Satori 服务端或令牌，重启插件（!!MCDR reload plugin）后才会再次尝试"
					)
					break
				limit = max_attempts if max_attempts > 0 else "∞"
				self.logger.warning(f"[Platinum] 第 {failures}/{limit} 次重连尝试")
			if self._stop.wait(backoff):
				break
			backoff = min(backoff * 2.0, max_backoff)

	def _connect_once(self) -> None:
		header = [f"Authorization: Bearer {self.settings.token}"]
		self.logger.info(f"[Platinum] 正在连接 Satori: {self.ws_url}")
		ws = websocket.create_connection(
			self.ws_url,
			header=header,
			timeout=15,
			enable_multithread=True,
			suppress_origin=True,
		)
		self._ws = ws
		ws.send(json.dumps({"op": 3, "body": {"token": self.settings.token}}))
		ws.settimeout(30.0)
		while not self._stop.is_set():
			try:
				raw = ws.recv()
			except websocket.WebSocketTimeoutException:
				# 空闲保活：长时间无下行数据时主动发 WS ping，避免被中间代理/服务端按空闲超时断开
				try:
					ws.ping()
				except Exception as e:
					raise SatoriError(f"keepalive ping failed: {e}")
				continue
			except Exception as e:
				raise SatoriError(str(e))
			if raw is None or raw == "" or raw == b"":
				raise SatoriError("WebSocket 连接被关闭")
			try:
				data = json.loads(raw)
			except (ValueError, TypeError):
				continue
			self._dispatch_frame(ws, data)
		try:
			ws.close()
		except Exception:
			pass

	def _dispatch_frame(self, ws, data: dict) -> None:
		op = data.get("op")
		body = data.get("body")
		if op == 4:  # READY
			self.logins = list((body or {}).get("logins") or [])
			self._apply_login()
			self.connected = True
			ids = ", ".join(
				f"{(l.get('platform') if isinstance(l, dict) else '?')}:"
				f"{(((l.get('user') or {}).get('id')) if isinstance(l, dict) else '?')}"
				for l in self.logins
			)
			self.logger.info(f"[Platinum] Satori 已就绪，登录账号: {ids or '(无)'}")
		elif op == 0:  # EVENT
			if isinstance(body, dict):
				try:
					self.on_event(body)
				except Exception as e:
					self.logger.warning(f"[Platinum] 处理 Satori 事件出错: {e}")
		elif op == 1:  # PING -> PONG
			sn = (body or {}).get("sn") if isinstance(body, dict) else None
			try:
				ws.send(json.dumps({"op": 2, "body": {"sn": sn}}))
			except Exception:
				pass

	# ---- 发送线程 ----
	def send_message(self, channel_id, content: str) -> None:
		if not content:
			return
		self._out_queue.put((str(channel_id), str(content)))

	def _send_loop(self) -> None:
		while not self._stop.is_set():
			item = self._out_queue.get()
			if item is None:
				break
			channel_id, text = item
			try:
				self._post_message(channel_id, text)
			except Exception as e:
				self.logger.warning(f"[Platinum] 转发到群 {channel_id} 失败: {e}")

	def _post_message(self, channel_id: str, text: str) -> None:
		self._apply_login()
		if not self.platform or not self.self_id:
			raise SatoriError("尚未确定 platform/self_id，无法发送消息")
		headers = {
			"Authorization": f"Bearer {self.settings.token}",
			"Satori-Platform": str(self.platform),
			"Satori-User-ID": str(self.self_id),
			"Content-Type": "application/json",
		}
		url = f"{self.http_base}/v1/message.create"
		resp = self._session.post(
			url,
			headers=headers,
			# content 是 XML 片段：< > & 必须转义，否则 <Bingo-玩家> 之类会被当作标签吞掉
			json={"channel_id": str(channel_id), "content": utils.escape_satori_text(text)},
			timeout=10,
		)
		if resp.status_code >= 400:
			raise SatoriError(f"HTTP {resp.status_code}: {resp.text[:200]}")

	def fetch_channel_name(self, channel_id) -> Optional[str]:
		"""查询频道/群名称（channel.get），失败返回 None。用于把 openid 显示成真名。"""
		self._apply_login()
		if not self.platform or not self.self_id:
			return None
		headers = {
			"Authorization": f"Bearer {self.settings.token}",
			"Satori-Platform": str(self.platform),
			"Satori-User-ID": str(self.self_id),
			"Content-Type": "application/json",
		}
		try:
			resp = requests.post(
				f"{self.http_base}/v1/channel.get",
				headers=headers,
				json={"channel_id": str(channel_id)},
				timeout=6,
			)
			if resp.status_code < 400:
				data = resp.json()
				if isinstance(data, dict):
					name = data.get("name")
					return str(name) if name else None
		except Exception:
			return None
		return None
