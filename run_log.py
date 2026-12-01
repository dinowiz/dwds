from datetime import datetime
from pathlib import Path
import tempfile


class RunLog:
    def __init__(self, directory):
        self.directory = directory
        self.path = None
        self.stream = None

    def start(self, kind):
        self.path = None
        self.directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.stream = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", buffering=1, delete=False, dir=self.directory,
            prefix=f"{stamp}_{kind}_", suffix=".log")
        self.path = Path(self.stream.name)

    def record(self, message):
        if self.stream:
            stamp = datetime.now().astimezone().isoformat(timespec="seconds")
            self.stream.write(f"[{stamp}] {message.rstrip()}\n")

    def close(self):
        stream, self.stream = self.stream, None
        if stream:
            stream.close()
