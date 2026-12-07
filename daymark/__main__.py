"""Desktop entry point and single-instance command forwarding."""
import argparse
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import QLockFile, QStandardPaths
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from . import desktop
from .store import Store
from .window import Window


def forward_activation(endpoint: str, command: str) -> bool:
    """Let the process that won the lock finish opening its activation socket."""
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        socket = QLocalSocket()
        socket.connectToServer(endpoint)
        if socket.waitForConnected(100):
            socket.write(command.encode())
            socket.flush()
            socket.waitForBytesWritten(500)
            socket.disconnectFromServer()
            return True
        time.sleep(0.05)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(prog="daymark")
    commands = parser.add_mutually_exclusive_group()
    commands.add_argument("--add", action="store_true")
    commands.add_argument("--today", action="store_true")
    args = parser.parse_args()
    command = "add" if args.add else "today" if args.today else "open"
    os.umask(0o077)
    app = QApplication([sys.argv[0]])
    app.setApplicationName("Daymark")
    app.setDesktopFileName(desktop.APP_ID)
    app.setQuitOnLastWindowClosed(False)
    runtime = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation)
    endpoint = os.path.join(runtime or str(desktop.STATE), "daymark")
    desktop.STATE.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(endpoint + ".lock")
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        return 0 if forward_activation(endpoint, command) else 1
    logging.basicConfig(level=logging.INFO, handlers=[
        RotatingFileHandler(desktop.STATE / "daymark.log", maxBytes=256_000, backupCount=3)
    ], format="%(asctime)s %(levelname)s %(message)s")
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    QLocalServer.removeServer(endpoint)
    if not server.listen(endpoint):
        logging.error("Could not listen for desktop activation: %s", server.errorString())
        return 1
    try:
        store = Store(desktop.DATA / "daymark.sqlite3")
        window = Window(store, desktop.settings())
    except Exception as error:
        logging.exception("Failed to start Daymark")
        QMessageBox.critical(None, "Daymark could not start", str(error))
        return 1

    def connection() -> None:
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()
            def read(peer=socket):
                data = bytes(peer.readAll()).decode(errors="ignore")
                if data in ("add", "today", "open"):
                    window.present(data)
            socket.readyRead.connect(read)
            socket.disconnected.connect(socket.deleteLater)
            read()

    server.newConnection.connect(connection)
    window.present(command)
    result = app.exec()
    server.close()
    store.db.close()
    return result


if __name__ == "__main__":
    sys.exit(main())
