"""Exercise installed wrapper copies without collector credentials or network access."""

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
COLLECTORS = {
    "messages": ["messages_collector.py"],
    "gmail": ["email_collector.py"],
    "calendar": ["calendar_collector.py", "classify_archive.py", "promote_archive.py"],
    "telegram": ["telegram_collector.py"],
    "plaud": ["plaud_collector.py"],
    "whatsapp": ["whatsapp_collector.py"],
}
PROBE = """import json, os, sys
from pathlib import Path
assert os.environ['PYTHONPATH'] == str(Path(os.environ['GBRAIN_OPS_REPO']) / 'src')
import wrapper_fixture
assert wrapper_fixture.VALUE == 'repo-source'
with open(os.environ['CALLS'], 'a') as handle:
    handle.write(json.dumps(Path(sys.argv[0]).name) + '\\n')
"""


@pytest.mark.parametrize("adapter", COLLECTORS)
@pytest.mark.parametrize("path_mode", ["unset", "empty", "poison", "runtime-poison"])
def test_wrapper_confines_pythonpath_for_collectors_and_reconciliation(tmp_path, adapter, path_mode):
    if adapter == "whatsapp" and path_mode == "runtime-poison":
        pytest.skip("WhatsApp wrapper does not source a runtime env file")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    wrapper = runtime / "run_fresh_sync.sh"
    shutil.copyfile(REPO / "adapters" / adapter / wrapper.name, wrapper)
    for name in COLLECTORS[adapter]:
        (runtime / name).write_text(PROBE)
    repo = tmp_path / "repo with spaces"
    (repo / "scripts").mkdir(parents=True)
    (repo / "src").mkdir()
    (repo / "src" / "wrapper_fixture.py").write_text("VALUE = 'repo-source'\n")
    (repo / "scripts" / "reconcile_archive.py").write_text(PROBE)
    poison = tmp_path / "foreign-site-packages"
    poison.mkdir()
    (poison / "json.py").write_text("raise RuntimeError('inherited Python package contamination')\n")
    calls = tmp_path / "calls.jsonl"
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env.update({
        "HOME": str(tmp_path),
        "PYTHON": sys.executable,
        "GBRAIN_OPS_OWNER_PYTHON": sys.executable,
        "GBRAIN_OPS_TELEGRAM_PYTHON": sys.executable,
        "GBRAIN_OPS_PLAUD_PYTHON": sys.executable,
        "GBRAIN_OPS_WHATSAPP_PYTHON": sys.executable,
        "GBRAIN_OPS_REPO": str(repo),
        "GBRAIN_OPS_ENV_FILE": str(runtime / "runtime.env"),
        "GBRAIN_OWNER_CREDENTIALS": str(tmp_path / "unused-credentials.json"),
        "GBRAIN_OWNER_RECEIPT_ROOT": str(tmp_path / "receipts"),
        "GBRAIN_OPS_LOG_ROOT": str(runtime / "logs"),
        "CALLS": str(calls),
    })
    if path_mode == "empty":
        env["PYTHONPATH"] = ""
    elif path_mode == "poison":
        # Also reject empty/current-directory entries and multiple inherited roots.
        env["PYTHONPATH"] = f"{poison}:.:{tmp_path}:"
    elif path_mode == "runtime-poison":
        (runtime / "runtime.env").write_text(f"PYTHONPATH={shlex.quote(str(poison))}\n")

    result = subprocess.run(["bash", str(wrapper)], env=env, text=True, capture_output=True)

    collector_log = runtime / "logs" / "collector-latest.log"
    detail = collector_log.read_text() if collector_log.exists() else ""
    assert result.returncode == 0, result.stderr + detail
    assert f"collector={adapter} status=acknowledged" in result.stdout
    observed = [json.loads(line) for line in calls.read_text().splitlines()]
    expected_collectors = COLLECTORS[adapter] * (3 if adapter == "telegram" else 1)
    assert observed == expected_collectors + ["reconcile_archive.py"] * (2 if adapter == "calendar" else 1)
    assert not (runtime / ".fresh-sync.lock").exists()
