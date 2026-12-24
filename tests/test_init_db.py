import subprocess
import sys


def test_init_db_registers_all_models():
    # A fresh process, because the test suite itself imports the portal models.
    code = "from job_board.init_db import BaseModel; print(*BaseModel.metadata.tables)"

    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )

    assert set(result.stdout.split()) == {
        "job",
        "job_tag",
        "payload",
        "portal",
        "portal_run",
        "tag",
    }
