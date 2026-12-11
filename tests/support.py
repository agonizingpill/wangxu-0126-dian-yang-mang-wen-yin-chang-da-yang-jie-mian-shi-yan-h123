"""Create an isolated persistent SQLite store for each business example."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from domain.seed import seed, samples
from runtime.storage import transaction


class BusinessCase(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.path = Path(self.directory) / "test.sqlite3"
        self.conn = self.enterContext(transaction(self.path))
        seed(self.conn)
        self.payload = samples()[self.kind]
