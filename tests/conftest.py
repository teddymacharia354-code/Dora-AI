"""Make test database isolation independent of module collection order."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

# Several regression fixtures recreate the app's configured schema. Set the target before any app import.
_database_dir = TemporaryDirectory(prefix="dora-pytest-")
os.environ["DATABASE_URL"] = "sqlite:///" + str(Path(_database_dir.name) / "suite.db")
os.environ.setdefault("JWT_SECRET", "dora-test-signing-key-not-for-deployment")
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
