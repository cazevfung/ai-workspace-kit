"""tools/auto_merge 测试的共用夹具入口：定义在 test_auto_merge.py，供兄弟模块复用。"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from test_auto_merge import (  # noqa: E402
    FAILING,
    FakeCenter,
    PASSING,
    REAL_RUN_TESTS,
    RepoFixture,
)
