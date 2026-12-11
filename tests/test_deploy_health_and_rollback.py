import ast
import os
import re
import subprocess
from unittest.mock import MagicMock, patch
import pytest

from scripts.deploy_to_oracle import (
    build_health_probe_command,
    build_rollback_command,
    deploy,
)

_EMBEDDED_PROBE_RE = re.compile(r'-c "(.*)"$', re.DOTALL)


def extract_embedded_probe_script(command: str) -> str:
    """Return the Python source embedded in the probe command's double-quoted `-c` argument."""
    match = _EMBEDDED_PROBE_RE.search(command)
    assert match, "probe command must embed its script in a double-quoted -c argument"
    return match.group(1)


def test_build_health_probe_command():
    cmd = build_health_probe_command("/home/ubuntu/ahc-bot", service_name="ahc-bot", probe_seconds=15)
    assert "/home/ubuntu/ahc-bot" in cmd
    assert "ahc-bot" in cmd
    assert "pm2" in cmd
    assert "jlist" in cmd
    assert "status" in cmd
    assert "restart_time" in cmd
    assert "crash-looping" in cmd


def test_build_health_probe_command_embeds_valid_python():
    """
    Regression guard: the probe runs via `python -c "<script>"`, so the embedded script
    MUST be syntactically valid Python. It was previously collapsed onto one `;`-joined
    line, which put a `while` body on the header's line -> SyntaxError on every deploy ->
    a false step-5 failure -> an automatic rollback that overwrote the live SQLite DB.
    """
    cmd = build_health_probe_command("/home/ubuntu/ahc-bot", service_name="ahc-bot", probe_seconds=15)
    probe_script = extract_embedded_probe_script(cmd)

    ast.parse(probe_script)

    # The script sits inside an outer double-quoted shell argument, so any of these
    # characters would be consumed/mangled by the remote shell before Python sees them.
    for unsafe in ('"', "\\", "$", "`"):
        assert unsafe not in probe_script, (
            f"embedded probe script must not contain shell-unsafe character {unsafe!r}"
        )


def test_build_health_probe_command_interpolates_arguments():
    cmd = build_health_probe_command("/opt/custom-bot", service_name="other-bot", probe_seconds=42)
    probe_script = extract_embedded_probe_script(cmd)
    assert "svc = 'other-bot'" in probe_script
    assert "duration = 42" in probe_script
    assert "/opt/custom-bot/venv/bin/python" in cmd


def test_build_rollback_command():
    backup_file = "onboarding.db.pre_deploy_20261107_120000"
    cmd = build_rollback_command("/home/ubuntu/ahc-bot", backup_file)
    assert "pm2 stop ahc-bot" in cmd
    assert f"cp -f /home/ubuntu/ahc-bot/backups/{backup_file} /home/ubuntu/ahc-bot/onboarding.db" in cmd
    assert "pm2 restart ahc-bot" in cmd


def test_deploy_dry_run(tmp_path, monkeypatch):
    dummy_key = tmp_path / "id_rsa"
    dummy_key.write_text("DUMMY_KEY", encoding="utf-8")
    dummy_kh = tmp_path / "known_hosts"
    dummy_kh.write_text("127.0.0.1 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDummyKeyForTestVerificationOnly\n", encoding="utf-8")

    monkeypatch.setenv("ORACLE_SSH_HOST", "127.0.0.1")
    monkeypatch.setenv("ORACLE_SSH_USER", "ubuntu")
    monkeypatch.setenv("ORACLE_SSH_KEY", str(dummy_key))
    monkeypatch.setenv("ORACLE_SSH_KNOWN_HOSTS", str(dummy_kh))

    ok = deploy(dry_run=True)
    assert ok is True


@patch("scripts.deploy_to_oracle.run_ssh")
@patch("scripts.deploy_to_oracle.run_scp")
@patch("scripts.deploy_to_oracle.validate_deployment_archive")
@patch("scripts.deploy_to_oracle.validate_deployment_manifest")
@patch("scripts.deploy_to_oracle.verify_pinned_host_keys")
def test_deploy_health_probe_failure_triggers_rollback(
    mock_verify_keys,
    mock_val_manifest,
    mock_val_archive,
    mock_scp,
    mock_ssh,
    tmp_path,
    monkeypatch,
):
    dummy_key = tmp_path / "id_rsa"
    dummy_key.write_text("DUMMY_KEY", encoding="utf-8")
    dummy_kh = tmp_path / "known_hosts"
    dummy_kh.write_text("127.0.0.1 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDummyKeyForTestVerificationOnly\n", encoding="utf-8")

    monkeypatch.setenv("ORACLE_SSH_HOST", "127.0.0.1")
    monkeypatch.setenv("ORACLE_SSH_USER", "ubuntu")
    monkeypatch.setenv("ORACLE_SSH_KEY", str(dummy_key))
    monkeypatch.setenv("ORACLE_SSH_KNOWN_HOSTS", str(dummy_kh))

    mock_entry = MagicMock()
    mock_entry.raw_line = "127.0.0.1 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIDummyKeyForTestVerificationOnly"
    mock_verified_keys = MagicMock()
    mock_verified_keys.entries = [mock_entry]
    mock_verified_keys.host_key_algorithms = ("ssh-ed25519",)
    mock_verify_keys.return_value = mock_verified_keys
    mock_val_manifest.return_value = [("config.py", str(tmp_path / "config.py"))]
    (tmp_path / "config.py").write_text("X = 1\n", encoding="utf-8")

    mock_scp.return_value = subprocess.CompletedProcess(args=["scp"], returncode=0, stdout="", stderr="")

    # Mock SSH calls in order:
    # 1. Pre-deploy backup (ok)
    # 2. Extract tar (ok)
    # 3. Pip install (ok)
    # 4. PM2 restart (ok)
    # 5. Health probe (FAILED: crash loop detected)
    # 6. Rollback command (ok)
    mock_ssh.side_effect = [
        subprocess.CompletedProcess(args=["ssh"], returncode=0, stdout="/home/ubuntu/ahc-bot/backups/test.db", stderr=""),
        subprocess.CompletedProcess(args=["ssh"], returncode=0, stdout="extracted", stderr=""),
        subprocess.CompletedProcess(args=["ssh"], returncode=0, stdout="pip ok", stderr=""),
        subprocess.CompletedProcess(args=["ssh"], returncode=0, stdout="pm2 restarted", stderr=""),
        subprocess.CompletedProcess(args=["ssh"], returncode=1, stdout="", stderr="ERROR: Service ahc-bot is crash-looping"),
        subprocess.CompletedProcess(args=["ssh"], returncode=0, stdout="Rollback complete", stderr=""),
    ]

    success = deploy(dry_run=False)
    assert success is False

    # Verify rollback command was called as 6th SSH command
    assert mock_ssh.call_count == 6
    rollback_call_cmd = mock_ssh.call_args_list[5][0][0]
    assert "pm2 stop ahc-bot" in rollback_call_cmd
    assert "pm2 restart ahc-bot" in rollback_call_cmd
