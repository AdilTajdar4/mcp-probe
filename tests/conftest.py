import shlex
import sys
from pathlib import Path

import pytest


@pytest.fixture
def command():
    return shlex.join(
        [sys.executable, str(Path(__file__).parent / "fixtures/mock_mcp_server.py")]
    )
