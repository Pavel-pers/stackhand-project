"""Embedded local AsyncSSH + SFTP fixture server for H-P2 tests (strictly 127.0.0.1:0)."""

from __future__ import annotations

import asyncio
import inspect
import os
import shlex
import socket
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

import asyncssh
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.x509.oid import NameOID

from stackhand.handles.ssh import Connection, HostReader

CommandHandler = Callable[[str], tuple[int, str, str] | Awaitable[tuple[int, str, str]]]


def generate_test_cert_pem(
    common_name: str,
    not_before: datetime,
    not_after: datetime,
    *,
    issuer_cn: str | None = None,
) -> bytes:
    """Generate a real self-signed X.509 PEM certificate with exact UTC validity bounds."""
    key = ed25519.Ed25519PrivateKey.generate()
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    issuer = (
        x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_cn)])
        if issuer_cn is not None
        else subject
    )
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(not_before.astimezone(UTC))
        .not_valid_after(not_after.astimezone(UTC))
        .sign(private_key=key, algorithm=None)
    )
    return cert.public_bytes(serialization.Encoding.PEM)


def get_unused_localhost_port() -> int:
    """Reserve and immediately release an ephemeral localhost TCP port that refuses connections."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _norm_sftp_path(raw: bytes | str) -> str:
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    if not text.startswith("/"):
        text = "/" + text
    return text.rstrip("/") or "/"


class _FixtureSSHServer(asyncssh.SSHServer):
    def __init__(self, host: FixtureHost) -> None:
        self._host = host

    def begin_auth(self, username: str) -> bool:
        self._host.auth_attempts.append((username, asyncio.get_running_loop().time()))
        return True

    def public_key_auth_supported(self) -> bool:
        return True

    def validate_public_key(self, username: str, key: asyncssh.SSHKey) -> bool:
        return username == self._host.allowed_user and key == self._host.user_public_key


class _AuditSFTPServer(asyncssh.SFTPServer):
    def __init__(self, channel: asyncssh.SSHServerChannel, host: FixtureHost) -> None:
        super().__init__(channel, chroot=os.fsencode(host.root))
        self._host = host
        self._open_file_paths: dict[int, str] = {}

    async def _maybe_drop_or_delay(self, op: str, norm_path: str) -> None:
        if op in {"stat", "lstat"} and norm_path in self._host.drop_on_stat_paths:
            self.channel.get_connection().abort()
            await asyncio.sleep(0.05)
            raise asyncssh.SFTPConnectionLost("forced drop on stat")
        if op == "open" and norm_path in self._host.drop_on_open_paths:
            self.channel.get_connection().abort()
            await asyncio.sleep(0.05)
            raise asyncssh.SFTPConnectionLost("forced drop on open")
        delay = self._host.delay_on_open_paths.get(norm_path) if op == "open" else None
        if delay is not None and delay > 0:
            await asyncio.sleep(delay)

    async def stat(self, path: bytes) -> Any:
        norm = _norm_sftp_path(path)
        self._host.sftp_ops.append(("stat", norm))
        await self._maybe_drop_or_delay("stat", norm)
        if norm in self._host.denied_stat_paths:
            raise asyncssh.SFTPPermissionDenied(f"denied stat: {norm}")
        st = super().stat(path)
        if norm in self._host.zero_size_stat_paths:
            attrs = asyncssh.SFTPAttrs.from_local(st) if isinstance(st, os.stat_result) else st
            assert isinstance(attrs, asyncssh.SFTPAttrs)
            attrs.size = 0
            return attrs
        return st

    async def lstat(self, path: bytes) -> Any:
        norm = _norm_sftp_path(path)
        self._host.sftp_ops.append(("lstat", norm))
        await self._maybe_drop_or_delay("lstat", norm)
        if norm in self._host.denied_stat_paths:
            raise asyncssh.SFTPPermissionDenied(f"denied lstat: {norm}")
        st = super().lstat(path)
        if norm in self._host.zero_size_stat_paths:
            attrs = asyncssh.SFTPAttrs.from_local(st) if isinstance(st, os.stat_result) else st
            assert isinstance(attrs, asyncssh.SFTPAttrs)
            attrs.size = 0
            return attrs
        return st

    async def scandir(self, path: bytes) -> AsyncIterator[asyncssh.SFTPName]:
        norm = _norm_sftp_path(path)
        self._host.sftp_ops.append(("scandir", norm))
        if norm in self._host.denied_listdir_paths or norm in self._host.denied_stat_paths:
            raise asyncssh.SFTPPermissionDenied(f"denied listdir: {norm}")
        async for entry in super().scandir(path):
            yield entry

    async def open(self, path: bytes, pflags: int, attrs: asyncssh.SFTPAttrs) -> Any:
        norm = _norm_sftp_path(path)
        self._host.sftp_ops.append(("open", norm))
        write_mask = asyncssh.FXF_WRITE | asyncssh.FXF_APPEND | asyncssh.FXF_CREAT | asyncssh.FXF_TRUNC
        if pflags & write_mask:
            self._host.write_operations.append(("sftp.open_write", norm))
        await self._maybe_drop_or_delay("open", norm)
        if norm in self._host.denied_open_paths or norm in self._host.denied_stat_paths:
            raise asyncssh.SFTPPermissionDenied(f"denied open: {norm}")
        if norm in self._host.sequential_file_bytes:
            seq = self._host.sequential_file_bytes[norm]
            idx = self._host._seq_cursors.get(norm, 0)
            payload = seq[min(idx, len(seq) - 1)]
            self._host._seq_cursors[norm] = idx + 1
            local_file = self._host.root / norm.lstrip("/")
            local_file.parent.mkdir(parents=True, exist_ok=True)
            local_file.write_bytes(payload)
        if norm in self._host.append_before_open_bytes:
            tail = self._host.append_before_open_bytes.pop(norm)
            local_file = self._host.root / norm.lstrip("/")
            with local_file.open("ab") as fh:
                fh.write(tail)
        fobj = super().open(path, pflags, attrs)
        self._open_file_paths[id(fobj)] = norm
        return fobj

    def read(self, file_obj: object, offset: int, size: int) -> Any:
        norm = self._open_file_paths.get(id(file_obj), "")
        cap = self._host.max_sftp_read_len
        effective_size = min(size, cap) if cap is not None and cap > 0 else size
        data = super().read(file_obj, offset, effective_size)
        if isinstance(data, bytes):
            self._host.sftp_read_sizes.append((norm, offset, size, len(data)))
        return data

    def fstat(self, file_obj: object) -> Any:
        norm = self._open_file_paths.get(id(file_obj))
        if norm is not None:
            self._host.sftp_ops.append(("fstat", norm))
        st = super().fstat(file_obj)
        if norm is not None and norm in self._host.append_after_fstat_bytes:
            tail = self._host.append_after_fstat_bytes.pop(norm)
            local_file = self._host.root / norm.lstrip("/")
            with local_file.open("ab") as fh:
                fh.write(tail)
        if norm in self._host.zero_size_stat_paths:
            attrs = asyncssh.SFTPAttrs.from_local(st) if isinstance(st, os.stat_result) else st
            assert isinstance(attrs, asyncssh.SFTPAttrs)
            attrs.size = 0
            return attrs
        return st

    def close(self, file_obj: object) -> None:
        self._open_file_paths.pop(id(file_obj), None)
        super().close(file_obj)

    def remove(self, path: bytes) -> None:
        self._host.write_operations.append(("sftp.remove", _norm_sftp_path(path)))
        raise asyncssh.SFTPPermissionDenied("read-only fixture")

    def rename(self, oldpath: bytes, newpath: bytes) -> None:
        self._host.write_operations.append(("sftp.rename", _norm_sftp_path(oldpath)))
        raise asyncssh.SFTPPermissionDenied("read-only fixture")

    def mkdir(self, path: bytes, attrs: asyncssh.SFTPAttrs) -> None:
        self._host.write_operations.append(("sftp.mkdir", _norm_sftp_path(path)))
        raise asyncssh.SFTPPermissionDenied("read-only fixture")

    def rmdir(self, path: bytes) -> None:
        self._host.write_operations.append(("sftp.rmdir", _norm_sftp_path(path)))
        raise asyncssh.SFTPPermissionDenied("read-only fixture")

    def setstat(self, path: bytes, attrs: asyncssh.SFTPAttrs) -> None:
        self._host.write_operations.append(("sftp.setstat", _norm_sftp_path(path)))
        raise asyncssh.SFTPPermissionDenied("read-only fixture")

    def symlink(self, oldpath: bytes, newpath: bytes) -> None:
        self._host.write_operations.append(("sftp.symlink", _norm_sftp_path(newpath)))
        raise asyncssh.SFTPPermissionDenied("read-only fixture")

    def link(self, oldpath: bytes, newpath: bytes) -> None:
        self._host.write_operations.append(("sftp.link", _norm_sftp_path(newpath)))
        raise asyncssh.SFTPPermissionDenied("read-only fixture")


class FixtureHost:
    """In-process AsyncSSH + SFTP test host with full operation auditing and fault injection."""

    def __init__(self, *, allowed_user: str = "reader") -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name) / "chroot"
        self.root.mkdir(parents=True, exist_ok=True)
        self.known_hosts_path = Path(self._tmpdir.name) / "known_hosts"

        self.allowed_user = allowed_user
        self.uid = "1000"
        self.groups = f"{allowed_user} adm"

        self.host_key = asyncssh.generate_private_key("ssh-ed25519")
        self.user_key = asyncssh.generate_private_key("ssh-ed25519")
        self.user_public_key = self.user_key.convert_to_public()

        self.auth_attempts: list[tuple[str, float]] = []
        self.commands: list[str] = []
        self.sftp_ops: list[tuple[str, str]] = []
        self.sftp_read_sizes: list[tuple[str, int, int, int]] = []
        self.write_operations: list[tuple[str, str]] = []

        self.allowed_sudo_steps: set[str] = set()
        self.passwd_required_sudo_steps: set[str] = set()
        self.sudo_missing: bool = False

        self.denied_stat_paths: set[str] = set()
        self.denied_open_paths: set[str] = set()
        self.denied_listdir_paths: set[str] = set()
        self.zero_size_stat_paths: set[str] = set()
        self.drop_on_stat_paths: set[str] = set()
        self.drop_on_open_paths: set[str] = set()
        self.drop_on_commands: set[str] = set()
        self.delay_on_open_paths: dict[str, float] = {}
        self.delay_on_commands: dict[str, float] = {}
        self.sequential_file_bytes: dict[str, list[bytes]] = {}
        self.append_before_open_bytes: dict[str, bytes] = {}
        self.append_after_fstat_bytes: dict[str, bytes] = {}
        self.max_sftp_read_len: int | None = None
        self._seq_cursors: dict[str, int] = {}

        self.exact_commands: dict[str, tuple[int, str, str]] = {}
        self.command_router: CommandHandler | None = None

        self._server: asyncssh.SSHAcceptor | None = None
        self.port: int = 0

    async def start(self) -> FixtureHost:
        self._server = await asyncssh.create_server(
            lambda: _FixtureSSHServer(self),
            "127.0.0.1",
            0,
            server_host_keys=[self.host_key],
            process_factory=self._handle_process,
            sftp_factory=lambda channel: _AuditSFTPServer(channel, self),
        )
        self.port = self._server.get_port()
        self.write_known_hosts()
        return self

    def write_known_hosts(self, key: asyncssh.SSHKey | None = None) -> None:
        pub = (key or self.host_key).export_public_key()
        self.known_hosts_path.write_bytes(f"[127.0.0.1]:{self.port} ".encode() + pub)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self._tmpdir.cleanup()

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    def write_fixture_file(
        self,
        remote_path: str,
        content: bytes | str,
        *,
        mtime: datetime | None = None,
    ) -> Path:
        local = self.root / remote_path.lstrip("/")
        local.parent.mkdir(parents=True, exist_ok=True)
        raw = content.encode("utf-8") if isinstance(content, str) else content
        local.write_bytes(raw)
        if mtime is not None:
            ts = mtime.astimezone(UTC).timestamp()
            os.utime(local, (ts, ts))
        return local

    def mkdir(self, remote_path: str) -> Path:
        local = self.root / remote_path.lstrip("/")
        local.mkdir(parents=True, exist_ok=True)
        return local

    def allow_sudo_step(self, step: tuple[str, ...]) -> None:
        self.allowed_sudo_steps.add(shlex.join(step))

    def require_passwd_sudo_step(self, step: tuple[str, ...]) -> None:
        self.passwd_required_sudo_steps.add(shlex.join(step))

    def make_connection(
        self,
        *,
        user: str | None = None,
        private_key: bytes | str | None = None,
        known_hosts: str | None = None,
        port: int | None = None,
    ) -> Connection:
        return Connection(
            host="127.0.0.1",
            user=user if user is not None else self.allowed_user,
            private_key=private_key if private_key is not None else self.user_key.export_private_key(),
            known_hosts=known_hosts if known_hosts is not None else str(self.known_hosts_path),
            port=port if port is not None else self.port,
        )

    def make_reader(
        self,
        *,
        sources: dict[str, str] | None = None,
        retry_delay_s: float = 0.02,
        connection: Connection | None = None,
    ) -> HostReader:
        return HostReader(
            connection=connection or self.make_connection(),
            sources=sources or {},
            retry_delay_s=retry_delay_s,
        )

    def reset_audit(self) -> None:
        self.auth_attempts.clear()
        self.commands.clear()
        self.sftp_ops.clear()
        self.sftp_read_sizes.clear()
        self.write_operations.clear()

    async def _handle_process(self, process: asyncssh.SSHServerProcess[Any]) -> None:
        cmd = str(process.command or "")
        self.commands.append(cmd)

        if cmd in self.drop_on_commands:
            process.channel.get_connection().abort()
            return

        delay = self.delay_on_commands.get(cmd)
        if delay is not None and delay > 0:
            await asyncio.sleep(delay)

        code, out, err = await self._dispatch_command(cmd)
        if out:
            process.stdout.write(out)
        if err:
            process.stderr.write(err)
        process.exit(code)

    async def _dispatch_command(self, cmd: str) -> tuple[int, str, str]:
        if cmd in self.exact_commands:
            return self.exact_commands[cmd]

        if self.command_router is not None:
            routed = self.command_router(cmd)
            if inspect.isawaitable(routed):
                routed = await routed
            return routed

        if cmd == "/usr/bin/id -u":
            return 0, f"{self.uid}\n", ""
        if cmd == "/usr/bin/id -un":
            return 0, f"{self.allowed_user}\n", ""
        if cmd == "/usr/bin/id -Gn":
            return 0, f"{self.groups}\n", ""

        if cmd.startswith("/usr/bin/sudo "):
            if self.sudo_missing:
                return 127, "", "/usr/bin/sudo: No such file or directory\n"
            marker = " -- "
            if marker not in cmd:
                return 1, "", "sudo: invalid list invocation\n"
            step_cmd = cmd.split(marker, 1)[1]
            if step_cmd in self.passwd_required_sudo_steps:
                return 0, f"(root) PASSWD: {step_cmd}\n", ""
            if step_cmd in self.allowed_sudo_steps:
                return 0, f"{step_cmd}\n", ""
            return 1, "", f"sudo: user {self.allowed_user} is not allowed to execute '{step_cmd}'\n"

        # Default exit 127 for unconfigured optional utilities
        return 127, "", f"command not found: {cmd}\n"


__all__ = [
    "FixtureHost",
    "generate_test_cert_pem",
    "get_unused_localhost_port",
]
