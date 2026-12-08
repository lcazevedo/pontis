# SPDX-License-Identifier: GPL-3.0-or-later
"""Single-instance GUI guard using QLockFile and QLocalServer IPC."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from pontis.infra.paths import data_dir

logger = logging.getLogger(__name__)

LOCK_FILENAME = "pontis-gui.lock"
MSG_SHOW = b"SHOW\n"
MSG_PING = b"PING\n"
ACK_OK = b"OK\n"


def derive_server_name(lock_path: Path) -> str:
    """Derive a short deterministic IPC server name for ``lock_path``."""
    digest = hashlib.sha256(str(lock_path.resolve()).encode("utf-8")).hexdigest()[:16]
    return f"pontis-gui-{digest}"


class SingleInstanceGuard(QObject):
    """Ensure only one GUI instance runs per data directory and forward launches."""

    activation_requested = Signal()

    def __init__(
        self,
        lock_dir: Path | None = None,
        *,
        server_name: str | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        target_dir = lock_dir if lock_dir is not None else data_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        self._lock_path = target_dir / LOCK_FILENAME
        self._lock_file = QLockFile(str(self._lock_path))
        self._lock_file.setStaleLockTime(0)
        self._server_name = server_name or derive_server_name(self._lock_path)
        self._server: QLocalServer | None = None
        self._is_primary = False

    @property
    def is_primary(self) -> bool:
        """Return True when this process holds the primary GUI lock."""
        return self._is_primary

    @property
    def server_name(self) -> str:
        """Return the local IPC server name."""
        return self._server_name

    @property
    def lock_path(self) -> Path:
        """Return the lock file path on disk."""
        return self._lock_path

    def acquire(self) -> bool:
        """Acquire the single-instance lock and start the IPC activation server."""
        if not self._lock_file.tryLock(0):
            return False

        QLocalServer.removeServer(self._server_name)
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not server.listen(self._server_name):
            logger.warning(
                "Failed to listen on single-instance socket %s: %s",
                self._server_name,
                server.errorString(),
            )
            server.close()
            self._lock_file.unlock()
            return False

        server.newConnection.connect(self._on_new_connection)
        self._server = server
        self._is_primary = True
        return True

    def notify_existing(self, *, show_window: bool = True, timeout_ms: int = 1500) -> bool:
        """Signal the primary instance via local IPC and wait for acknowledgment."""
        socket = QLocalSocket()
        socket.connectToServer(self._server_name)
        if not socket.waitForConnected(timeout_ms):
            socket.abort()
            return False

        payload = MSG_SHOW if show_window else MSG_PING
        socket.write(payload)
        socket.flush()
        socket.waitForBytesWritten(timeout_ms)
        socket.waitForReadyRead(timeout_ms)
        socket.disconnectFromServer()
        if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
            socket.waitForDisconnected(min(timeout_ms, 200))
        return True

    def _on_new_connection(self) -> None:
        """Handle incoming activation messages from secondary launches."""
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            if socket is None:
                continue
            self._attach_client_socket(socket)

    def _attach_client_socket(self, socket: QLocalSocket) -> None:
        """Read one activation command from ``socket``, acknowledge, and close."""
        handled = False

        def process_socket() -> None:
            nonlocal handled
            if handled:
                return
            if socket.bytesAvailable() <= 0:
                return
            handled = True
            data = socket.readAll().data()
            socket.write(ACK_OK)
            socket.flush()
            socket.disconnectFromServer()
            if b"SHOW" in data:
                self.activation_requested.emit()

        socket.readyRead.connect(process_socket)
        socket.disconnected.connect(socket.deleteLater)
        if socket.bytesAvailable() > 0:
            process_socket()

    def release(self) -> None:
        """Stop the IPC server and release the lock file (idempotent)."""
        if self._server is not None:
            self._server.close()
            self._server = None
        if self._is_primary:
            QLocalServer.removeServer(self._server_name)
            self._lock_file.unlock()
            self._is_primary = False
