"""Organization-local Relate connections for trusted backend callers."""

import os
import shutil
from contextlib import contextmanager
from pathlib import Path
from stat import S_IMODE
import time

from . import schema


class GraphUnavailable(RuntimeError):
    """The organization projection is unavailable."""


class GraphStore:
    def __init__(self, root: Path):
        self.root = root.absolute()

    @classmethod
    def configured(cls):
        root = os.environ.get("DORA_GRAPH_ROOT")
        if not root:
            raise GraphUnavailable("Infrastructure intelligence storage is disabled")
        return cls(Path(root))

    @staticmethod
    def _private_directory(path: Path, create: bool):
        if create:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.is_symlink() or not path.is_dir():
            raise GraphUnavailable("Infrastructure intelligence storage is unavailable")
        mode = S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            raise GraphUnavailable("Infrastructure intelligence storage requires a private directory")

    def _tenant_path(self, organization_id: int) -> Path:
        if type(organization_id) is not int or organization_id <= 0:
            raise ValueError("Invalid organization")
        return self.root / str(organization_id)

    def heartbeat(self):
        self._private_directory(self.root, create=True)
        (self.root / ".worker-heartbeat").touch(mode=0o600)

    def worker_available(self):
        try:
            self._private_directory(self.root, create=False)
            return 0 <= time.time() - (self.root / ".worker-heartbeat").stat().st_mtime < 60
        except (OSError, GraphUnavailable):
            return False

    def remove(self, organization_id: int):
        """Remove a closed organization's projection while its canonical row is locked."""
        path = self._tenant_path(organization_id)
        if not self.root.exists():
            return
        self._private_directory(self.root, create=False)
        if path.exists() or path.is_symlink():
            self._private_directory(path, create=False)
            shutil.rmtree(path)

    @contextmanager
    def open(self, organization_id: int, *, read_only: bool = True):
        path = self._tenant_path(organization_id)
        try:
            self._private_directory(self.root, create=not read_only)
            self._private_directory(path, create=not read_only)
            import relate

            connection = relate.connect(str(path), read_only=read_only)
        except GraphUnavailable:
            raise
        except Exception:
            raise GraphUnavailable("Infrastructure intelligence storage is unavailable") from None
        try:
            self._schema(connection, read_only)
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _schema(connection, read_only):
        try:
            versions = connection.execute(schema.READ_VERSION).fetchall()
            if not versions:
                if read_only:
                    raise GraphUnavailable("Infrastructure intelligence has not been projected yet")
                connection.execute(schema.CREATE_VERSION, {"version": schema.VERSION}).consume()
                return
        except GraphUnavailable:
            raise
        except Exception:
            raise GraphUnavailable("Infrastructure intelligence schema is unavailable") from None
        if len(versions) != 1 or versions[0]["version"] != schema.VERSION:
            raise GraphUnavailable("Infrastructure intelligence schema requires a rebuild")
