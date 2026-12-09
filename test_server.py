import sys
import unittest
from pathlib import Path


def _suite() -> unittest.TestSuite:
    loader = unittest.defaultTestLoader
    root = Path(__file__).resolve().parent
    return loader.discover(str(root / "tests"), top_level_dir=str(root))


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None) -> unittest.TestSuite:
    if "discover" in sys.argv:
        return unittest.TestSuite()
    return _suite()


if __name__ == "__main__":
    runner = unittest.TextTestRunner()
    result = runner.run(_suite())
    raise SystemExit(not result.wasSuccessful())
