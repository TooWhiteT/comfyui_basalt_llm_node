"""Run and control a local Basalt 0.7.2 server owned by this extension."""

import atexit
import http.client
import json
import logging
import os
import queue
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .launch_options import HOST


LOGGER = logging.getLogger("comfyui_basalt_llm_node")
POLL_SECONDS = 0.25
RESPONSE_LIMIT = 4 * 1024 * 1024


class BasaltHTTPError(RuntimeError):
    def __init__(self, path, status, message):
        super().__init__(f"Basalt {path} 返回 HTTP {status}：{message}")
        self.status = status


class BasaltServer:
    def __init__(self, options, owner):
        self.options = options
        self.owner = owner
        self.model = None
        self.modalities = ()
        self.api_key = secrets.token_urlsafe(32)
        self.scratch = tempfile.TemporaryDirectory(
            prefix="comfyui-basalt-", ignore_cleanup_errors=True
        )
        directory = Path(self.scratch.name)
        self.log_path = directory / "basalt.log"
        key_path = directory / "key"
        try:
            key_path.write_text(self.api_key + "\n", encoding="ascii")
            flags = (
                {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                if os.name == "nt"
                else {"start_new_session": True}
            )
            with self.log_path.open("wb") as log:
                self.process = subprocess.Popen(
                    [*options.argv, "--api-key-file", str(key_path)],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    **flags,
                )
        except BaseException:
            self.scratch.cleanup()
            raise

    @property
    def alive(self):
        return self.process.poll() is None

    def log_tail(self):
        try:
            with self.log_path.open("rb") as log:
                log.seek(max(0, self.log_path.stat().st_size - 4000))
                return log.read().decode("utf-8", errors="replace").strip()
        except OSError:
            return ""

    def failure(self, message):
        tail = self.log_tail()
        return RuntimeError(f"{message}\n\nBasalt 日志\n{tail}" if tail else message)

    def request(self, method, path, *, timeout, payload=None):
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "Connection": "close",
        }
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        connection = http.client.HTTPConnection(
            HOST, self.options.port, timeout=timeout
        )
        try:
            connection.request(method, path, body=data, headers=headers)
            with connection.getresponse() as response:
                status = response.status
                body = response.read(RESPONSE_LIMIT + 1)
        finally:
            connection.close()
        if len(body) > RESPONSE_LIMIT:
            raise RuntimeError(f"Basalt {path} 的响应超过 4 MiB。")
        try:
            result = json.loads(body)
        except ValueError:
            result = None
        if not 200 <= status < 300:
            error = result.get("error", {}) if isinstance(result, dict) else {}
            message = error.get("message") if isinstance(error, dict) else error
            raise BasaltHTTPError(
                path, status, message or body[:600].decode("utf-8", errors="replace")
            )
        if not isinstance(result, dict):
            raise RuntimeError(f"Basalt {path} 返回了无效的 JSON 对象。")
        return result

    def post_interruptible(self, path, payload, timeout, check_interrupt):
        outcomes = queue.SimpleQueue()

        def send():
            try:
                outcomes.put(
                    (self.request("POST", path, timeout=timeout, payload=payload), None)
                )
            except Exception as error:
                outcomes.put((None, error))

        check_interrupt()
        deadline = time.monotonic() + timeout
        threading.Thread(target=send, name="comfyui-basalt-http", daemon=True).start()
        while True:
            check_interrupt()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"等待 Basalt {path} 超时（{timeout:g} 秒）。")
            try:
                result, error = outcomes.get(timeout=min(POLL_SECONDS, remaining))
            except queue.Empty:
                continue
            check_interrupt()
            if isinstance(error, TimeoutError):
                raise RuntimeError(
                    f"等待 Basalt {path} 超时（{timeout:g} 秒）。"
                ) from error
            if isinstance(error, (OSError, http.client.HTTPException)):
                raise self.failure(f"无法完成 Basalt {path} 请求：{error}") from error
            if error is not None:
                raise error
            return result

    def wait_ready(self, timeout, check_interrupt):
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            check_interrupt()
            if not self.alive:
                raise self.failure(
                    f"Basalt 在就绪前退出，退出码 {self.process.returncode}。"
                )
            try:
                row = self.check_model(deadline, check_interrupt)
            except (ConnectionError, TimeoutError, http.client.RemoteDisconnected):
                row = None
            except BasaltHTTPError as error:
                if error.status not in (409, 503):
                    raise
                row = None
            if row is not None:
                self.model = row["id"]
                self.modalities = tuple(
                    row.get("architecture", {}).get("input_modalities", ())
                )
                return
            time.sleep(min(POLL_SECONDS, remaining))
        raise self.failure(
            f"等待 Basalt 模型就绪超时（{timeout:g} 秒，端口 {self.options.port}）。"
        )

    def check_model(self, deadline, check_interrupt):
        health = self.request(
            "GET", "/health", timeout=min(1, max(0.05, deadline - time.monotonic()))
        )
        if health.get("service") != "basalt":
            raise RuntimeError(
                f"端口 {self.options.port} 的服务未返回 Basalt 健康状态。"
            )
        models = self.request(
            "GET", "/v1/models", timeout=min(1, max(0.05, deadline - time.monotonic()))
        )
        rows = models.get("data", [])
        statuses = {row["id"]: row.get("status", {}).get("value") for row in rows}
        if alias := self.options.model_alias:
            row = next((item for item in rows if item["id"] == alias), None)
            if row is None:
                raise ValueError(
                    f"Basalt 模型列表中找不到 {alias!r}，可用别名 {', '.join(statuses)}。"
                )
            if statuses[alias] == "failed":
                raise self.failure(f"Basalt 模型 {alias} 启动失败。")
        else:
            eligible = [
                item
                for item in rows
                if statuses[item["id"]] in ("loaded", "unloaded", "loading")
            ]
            row = next(
                (item for item in eligible if item["id"] == health.get("model")), None
            )
            if row is None and eligible:
                row = eligible[0]
        if row is None:
            return None
        model_status = statuses[row["id"]]
        if model_status == "loaded" or (
            model_status == "unloaded" and self.options.lazy
        ):
            return row
        if (
            model_status == "unloaded"
            and not health.get("loading")
            and not health.get("swap")
        ):
            remaining = deadline - time.monotonic()
            if remaining > 0:
                result = self.post_interruptible(
                    "/v1/load", {"model": row["id"]}, remaining, check_interrupt
                )
                if result.get("loaded") is True:
                    return row
        return None

    def unload(self, timeout, check_interrupt):
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                result = self.post_interruptible(
                    "/v1/unload", {"model": self.model}, remaining, check_interrupt
                )
            except BasaltHTTPError as error:
                if error.status != 409:
                    raise
                time.sleep(min(POLL_SECONDS, remaining))
                continue
            if (
                result.get("status") in ("unloaded", "not loaded")
                and result.get("loaded") is False
            ):
                return
            raise self.failure(
                f"Basalt 未确认模型已卸载，状态 {result.get('status')!r}。"
            )
        raise self.failure("等待 Basalt 卸载模型超时。")

    def stop(self):
        if self.alive:
            if os.name == "nt":
                # The Windows CLI is a launcher, so terminate the owned tree, not only its root PID.
                if self.model is not None:
                    try:
                        self.request(
                            "POST",
                            "/v1/unload",
                            timeout=5,
                            payload={"model": self.model},
                        )
                    except (OSError, http.client.HTTPException, RuntimeError):
                        LOGGER.debug(
                            "Basalt model did not unload before tree shutdown",
                            exc_info=True,
                        )
                taskkill = (
                    Path(os.environ.get("SystemRoot", r"C:\Windows"))
                    / "System32"
                    / "taskkill.exe"
                )
                result = subprocess.run(
                    [str(taskkill), "/PID", str(self.process.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=12,
                    check=False,
                )
                if result.returncode and self.alive:
                    message = result.stderr.decode(errors="replace").strip()
                    raise self.failure(
                        f"无法结束 Basalt 进程树（PID {self.process.pid}）：{message}"
                    )
                self.process.wait(timeout=8)
            else:
                self.process.terminate()
                try:
                    self.process.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=5)
        self.scratch.cleanup()


class ServerManager:
    def __init__(self):
        self.lock = threading.RLock()
        self.servers = {}

    def start(self, options, owner, timeout, before_start, check_interrupt):
        with self.lock:
            check_interrupt()
            server = self.servers.get(options.port)
            if server is not None and not server.alive:
                self.stop(server)
                server = None
            if server is not None:
                if server.options != options or (
                    server.owner is not None and server.owner != owner
                ):
                    raise RuntimeError(
                        f"端口 {options.port} 已有不同配置或其他任务使用的 Basalt 服务。"
                    )
            else:
                with socket.socket() as probe:
                    probe.settimeout(0.3)
                    if probe.connect_ex((HOST, options.port)) == 0:
                        raise RuntimeError(
                            f"端口 {options.port} 已被其他服务使用，请勾选 port 并换一个端口。"
                        )
            before_start()
            check_interrupt()
            if server is None:
                server = BasaltServer(options, owner)
                self.servers[options.port] = server
            server.owner = owner
            try:
                server.wait_ready(timeout, check_interrupt)
            except BaseException:
                self.stop_after_error(server)
                raise
            return server

    @contextmanager
    def using(self, server):
        with self.lock:
            if self.servers.get(server.options.port) is not server:
                raise RuntimeError("Basalt 服务已停止，请从 Basalt Start 重新运行。")
            if not server.alive:
                error = server.failure(
                    "Basalt 在两次节点调用之间退出，请从 Basalt Start 重新运行。"
                )
                self.stop_after_error(server)
                raise error
            try:
                yield
            except BaseException:
                self.stop_after_error(server)
                raise

    def stop(self, server):
        with self.lock:
            server.stop()
            port = server.options.port
            if self.servers.get(port) is server:
                del self.servers[port]

    def stop_after_error(self, server):
        try:
            self.stop(server)
        except Exception:
            LOGGER.exception(
                "Failed to clean up Basalt on port %s", server.options.port
            )

    def prompt_ended(self, owner):
        with self.lock:
            for server in tuple(self.servers.values()):
                if owner is None or server.owner == owner:
                    self.stop_after_error(server)


SERVERS = ServerManager()
atexit.register(SERVERS.prompt_ended, None)
