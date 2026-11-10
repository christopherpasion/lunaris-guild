import base64
import hashlib
import hmac
import os
import struct
import subprocess
from pathlib import Path
from typing import Tuple
from unittest.mock import patch

import pytest

from scripts import deploy_to_oracle as deploy_mod
from scripts.deploy_to_oracle import (
    DeploymentConfigError,
    HostKeyVerificationError,
    compute_openssh_sha256_fingerprint,
    deploy,
    load_ssh_config,
    normalize_sha256_fingerprint,
    verify_pinned_host_keys,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_wire_pubkey(key_type: str, raw_material: bytes) -> Tuple[str, str]:
    """Construct a deterministic OpenSSH wire-format public key (base64, SHA256 fingerprint)."""
    kt_bytes = key_type.encode("ascii")
    payload = (
        struct.pack(">I", len(kt_bytes))
        + kt_bytes
        + struct.pack(">I", len(raw_material))
        + raw_material
    )
    b64 = base64.b64encode(payload).decode("ascii")
    fp = "SHA256:" + base64.b64encode(hashlib.sha256(payload).digest()).decode("ascii").rstrip("=")
    return b64, fp


def _hash_known_hosts_token(lookup_host: str, salt: bytes = b"0123456789abcdef0123") -> str:
    mac = hmac.new(salt, lookup_host.encode("utf-8"), hashlib.sha1).digest()
    return f"|1|{base64.b64encode(salt).decode('ascii')}|{base64.b64encode(mac).decode('ascii')}"


@pytest.fixture
def ssh_fixture(tmp_path: Path):
    key_file = tmp_path / "id_ed25519_test"
    key_file.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\ntest\n-----END OPENSSH PRIVATE KEY-----\n", encoding="utf-8")

    ed25519_b64, ed25519_fp = _make_wire_pubkey("ssh-ed25519", b"\x11" * 32)
    alt_ed25519_b64, alt_ed25519_fp = _make_wire_pubkey("ssh-ed25519", b"\x22" * 32)
    rsa_b64, rsa_fp = _make_wire_pubkey("ssh-rsa", b"\x33" * 64)

    known_hosts = tmp_path / "known_hosts"
    return {
        "tmp_path": tmp_path,
        "key_file": key_file,
        "known_hosts": known_hosts,
        "ed25519_b64": ed25519_b64,
        "ed25519_fp": ed25519_fp,
        "alt_ed25519_b64": alt_ed25519_b64,
        "alt_ed25519_fp": alt_ed25519_fp,
        "rsa_b64": rsa_b64,
        "rsa_fp": rsa_fp,
    }


def test_trusted_plaintext_and_hashed_known_hosts_succeed(ssh_fixture):
    kh = ssh_fixture["known_hosts"]
    hashed_2222 = _hash_known_hosts_token("[203.0.113.10]:2222")
    kh.write_text(
        f"# Pinned test hosts\n"
        f"203.0.113.10 ssh-ed25519 {ssh_fixture['ed25519_b64']} test@vm\n"
        f"{hashed_2222} ssh-ed25519 {ssh_fixture['alt_ed25519_b64']}\n",
        encoding="utf-8",
    )

    cfg_default = load_ssh_config(
        {
            "ORACLE_SSH_HOST": "ubuntu@203.0.113.10",
            "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
            "ORACLE_SSH_KNOWN_HOSTS": str(kh),
        }
    )
    verified_22 = verify_pinned_host_keys(cfg_default)
    assert len(verified_22.entries) == 1
    assert verified_22.entries[0].fingerprint == ssh_fixture["ed25519_fp"]
    assert verified_22.host_key_algorithms == ("ssh-ed25519",)

    cfg_2222 = load_ssh_config(
        {
            "ORACLE_VM_HOST": "ubuntu@203.0.113.10",
            "ORACLE_SSH_PORT": "2222",
            "ORACLE_SSH_KEY_PATH": str(ssh_fixture["key_file"]),
            "ORACLE_SSH_KNOWN_HOSTS": str(kh),
            "ORACLE_SSH_HOST_KEY_FINGERPRINT": ssh_fixture["alt_ed25519_fp"],
        }
    )
    verified_2222 = verify_pinned_host_keys(cfg_2222)
    assert len(verified_2222.entries) == 1
    assert verified_2222.entries[0].fingerprint == ssh_fixture["alt_ed25519_fp"]

    ssh_cmd = deploy_mod.build_ssh_command(
        "echo ok", cfg_2222, str(kh), verified_2222.host_key_algorithms
    )
    scp_cmd = deploy_mod.build_scp_command(
        "bundle.tar.gz", "/tmp/bundle.tar.gz", cfg_2222, str(kh), verified_2222.host_key_algorithms
    )
    assert "-p" in ssh_cmd and ssh_cmd[ssh_cmd.index("-p") + 1] == "2222"
    assert "-P" in scp_cmd and scp_cmd[scp_cmd.index("-P") + 1] == "2222"
    assert "StrictHostKeyChecking=yes" in ssh_cmd
    assert "StrictHostKeyChecking=yes" in scp_cmd
    assert "StrictHostKeyChecking=no" not in ssh_cmd
    assert "StrictHostKeyChecking=accept-new" not in ssh_cmd


def test_fingerprint_pin_isolates_only_pinned_key_and_runs_deploy_cleanly(ssh_fixture):
    kh = ssh_fixture["known_hosts"]
    kh.write_text(
        f"203.0.113.10 ssh-rsa {ssh_fixture['rsa_b64']}\n"
        f"203.0.113.10 ssh-ed25519 {ssh_fixture['ed25519_b64']}\n",
        encoding="utf-8",
    )

    env = {
        "ORACLE_SSH_HOST": "ubuntu@203.0.113.10",
        "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
        "ORACLE_SSH_KNOWN_HOSTS": str(kh),
        "ORACLE_SSH_HOST_KEY_FINGERPRINT": ssh_fixture["ed25519_fp"],
        "ORACLE_REMOTE_DIR": "/home/ubuntu/ahc-bot",
    }

    recorded_cmds = []
    observed_pin_file_contents = []
    observed_pin_paths = []

    def fake_subprocess_run(cmd, capture_output=True, text=True):
        recorded_cmds.append(list(cmd))
        kh_opt = [arg for arg in cmd if arg.startswith("UserKnownHostsFile=")]
        assert len(kh_opt) == 1
        pin_path = kh_opt[0].split("=", 1)[1].strip('"')
        observed_pin_paths.append(pin_path)
        observed_pin_file_contents.append(Path(pin_path).read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    with patch.object(deploy_mod, "PATHS_TO_SYNC", ["config.py"]), patch.object(
        deploy_mod.subprocess, "run", side_effect=fake_subprocess_run
    ):
        assert deploy(env=env, dry_run=False) is True

    # Stages: pre-backup ssh, scp upload, extract ssh, pip ssh, pm2 ssh, and health-probe ssh
    assert len(recorded_cmds) in (5, 6)
    assert recorded_cmds[0][0] == "ssh"
    assert recorded_cmds[1][0] == "scp"
    for cmd in recorded_cmds:
        assert "StrictHostKeyChecking=yes" in cmd
        assert "BatchMode=yes" in cmd
        assert "IdentitiesOnly=yes" in cmd
        assert "UpdateHostKeys=no" in cmd
        assert "GlobalKnownHostsFile=none" in cmd
        assert "HostKeyAlgorithms=ssh-ed25519" in cmd
        assert "--" in cmd
        assert "StrictHostKeyChecking=no" not in cmd

    # Isolated UserKnownHostsFile must exclude the unpinned ssh-rsa entry
    for content in observed_pin_file_contents:
        assert "ssh-ed25519" in content
        assert "ssh-rsa" not in content

    # Temporary isolated known_hosts file must be deleted on exit
    for p in set(observed_pin_paths):
        assert not os.path.exists(p)


def test_unknown_host_key_rejected_before_any_subprocess_execution(ssh_fixture):
    kh = ssh_fixture["known_hosts"]
    # Missing file
    env_missing = {
        "ORACLE_SSH_HOST": "ubuntu@203.0.113.10",
        "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
        "ORACLE_SSH_KNOWN_HOSTS": str(ssh_fixture["tmp_path"] / "nonexistent_known_hosts"),
    }
    with patch.object(deploy_mod.subprocess, "run") as mock_run:
        assert deploy(env=env_missing) is False
        assert mock_run.call_count == 0

    # File exists, but only contains a different host + negated target + wildcard
    kh.write_text(
        f"198.51.100.77 ssh-ed25519 {ssh_fixture['ed25519_b64']}\n"
        f"!203.0.113.10,203.0.113.10 ssh-ed25519 {ssh_fixture['ed25519_b64']}\n",
        encoding="utf-8",
    )
    env_unknown = {
        "ORACLE_SSH_HOST": "ubuntu@203.0.113.10",
        "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
        "ORACLE_SSH_KNOWN_HOSTS": str(kh),
    }
    with patch.object(deploy_mod.subprocess, "run") as mock_run:
        assert deploy(env=env_unknown) is False
        assert mock_run.call_count == 0

    # Wildcard host entries in known_hosts must never satisfy production host-key pinning
    kh.write_text(f"* ssh-ed25519 {ssh_fixture['ed25519_b64']}\n", encoding="utf-8")
    cfg = load_ssh_config(env_unknown)
    with pytest.raises(HostKeyVerificationError, match="Wildcard host pattern"):
        verify_pinned_host_keys(cfg)


def test_mismatched_revoked_conflicting_and_forged_host_keys_rejected(ssh_fixture):
    kh = ssh_fixture["known_hosts"]
    kh.write_text(
        f"203.0.113.10 ssh-ed25519 {ssh_fixture['ed25519_b64']}\n",
        encoding="utf-8",
    )

    # 1. Explicit fingerprint mismatch -> rejected pre-flight with 0 subprocess calls
    env_mismatch = {
        "ORACLE_SSH_HOST": "ubuntu@203.0.113.10",
        "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
        "ORACLE_SSH_KNOWN_HOSTS": str(kh),
        "ORACLE_SSH_HOST_KEY_FINGERPRINT": ssh_fixture["alt_ed25519_fp"],
    }
    with patch.object(deploy_mod.subprocess, "run") as mock_run:
        assert deploy(env=env_mismatch) is False
        assert mock_run.call_count == 0

    # 2. Conflicting second key of same algorithm when one is pinned -> rejected
    kh.write_text(
        f"203.0.113.10 ssh-ed25519 {ssh_fixture['ed25519_b64']}\n"
        f"203.0.113.10 ssh-ed25519 {ssh_fixture['alt_ed25519_b64']}\n",
        encoding="utf-8",
    )
    cfg_conflict = load_ssh_config(
        {
            "ORACLE_SSH_HOST": "ubuntu@203.0.113.10",
            "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
            "ORACLE_SSH_KNOWN_HOSTS": str(kh),
            "ORACLE_SSH_HOST_KEY_FINGERPRINT": ssh_fixture["ed25519_fp"],
        }
    )
    with pytest.raises(HostKeyVerificationError, match="Conflicting unpinned"):
        verify_pinned_host_keys(cfg_conflict)

    # 3. @revoked host key in known_hosts -> rejected even if another valid key is present
    kh.write_text(
        f"203.0.113.10 ssh-ed25519 {ssh_fixture['ed25519_b64']}\n"
        f"@revoked 203.0.113.10 ssh-ed25519 {ssh_fixture['alt_ed25519_b64']}\n",
        encoding="utf-8",
    )
    cfg_revoked = load_ssh_config(
        {
            "ORACLE_SSH_HOST": "ubuntu@203.0.113.10",
            "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
            "ORACLE_SSH_KNOWN_HOSTS": str(kh),
        }
    )
    with pytest.raises(HostKeyVerificationError, match="@revoked"):
        verify_pinned_host_keys(cfg_revoked)

    # 4. Forged key type inside wire payload & weak ssh-dss algorithm -> rejected
    with pytest.raises(HostKeyVerificationError, match="does not match declared type"):
        compute_openssh_sha256_fingerprint("ssh-ed25519", ssh_fixture["rsa_b64"])

    dss_b64, _ = _make_wire_pubkey("ssh-dss", b"\x44" * 32)
    with pytest.raises(HostKeyVerificationError, match="Unsupported or weak"):
        compute_openssh_sha256_fingerprint("ssh-dss", dss_b64)

    with pytest.raises(HostKeyVerificationError):
        normalize_sha256_fingerprint("MD5:aa:bb:cc:dd")


def test_live_handshake_host_key_mismatch_aborts_immediately(ssh_fixture, capsys):
    kh = ssh_fixture["known_hosts"]
    kh.write_text(
        f"203.0.113.10 ssh-ed25519 {ssh_fixture['ed25519_b64']}\n",
        encoding="utf-8",
    )
    env = {
        "ORACLE_SSH_HOST": "ubuntu@203.0.113.10",
        "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
        "ORACLE_SSH_KNOWN_HOSTS": str(kh),
    }

    mitm_stderr = (
        "@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@\n"
        "@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @\n"
        "@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@\n"
        "Host key verification failed.\n"
    )
    with patch.object(
        deploy_mod.subprocess,
        "run",
        return_value=subprocess.CompletedProcess(["ssh"], 255, stdout="", stderr=mitm_stderr),
    ) as mock_run:
        assert deploy(env=env, dry_run=False) is False
        # Must abort at step [1/5] without uploading archive or restarting PM2
        assert mock_run.call_count == 1

    captured = capsys.readouterr().out
    assert "CRITICAL SECURITY ERROR" in captured


def test_option_injection_and_placeholder_configs_rejected(ssh_fixture):
    kh = ssh_fixture["known_hosts"]
    kh.write_text(f"203.0.113.10 ssh-ed25519 {ssh_fixture['ed25519_b64']}\n", encoding="utf-8")

    bad_envs = [
        {},  # missing host and key
        {
            "ORACLE_SSH_HOST": "ubuntu@<PRODUCTION_OCI_VM_IP>",
            "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
            "ORACLE_SSH_KNOWN_HOSTS": str(kh),
        },
        {
            "ORACLE_SSH_HOST": "-oProxyCommand=evil",
            "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
            "ORACLE_SSH_KNOWN_HOSTS": str(kh),
        },
        {
            "ORACLE_SSH_HOST": "ubuntu@203.0.113.10",
            "ORACLE_SSH_KEY": str(ssh_fixture["key_file"]),
            "ORACLE_SSH_KNOWN_HOSTS": str(kh),
            "ORACLE_REMOTE_DIR": "/home/ubuntu/ahc-bot;rm -rf /",
        },
    ]
    for bad_env in bad_envs:
        with pytest.raises(DeploymentConfigError):
            load_ssh_config(bad_env)


def test_repository_contains_no_disabled_ssh_host_key_checks_or_hardcoded_vm_secrets():
    scan_targets = [
        REPO_ROOT / "bot.py",
        REPO_ROOT / "config.py",
        REPO_ROOT / "database.py",
        REPO_ROOT / ".env.example",
    ]
    for subdir in ("scripts", "services", "cogs", "db"):
        folder = REPO_ROOT / subdir
        if folder.is_dir():
            scan_targets.extend(sorted(folder.rglob("*.py")))
            scan_targets.extend(sorted(folder.rglob("*.sh")))

    forbidden_literals = (
        "StrictHostKeyChecking=no",
        "StrictHostKeyChecking=accept-new",
        "AutoAddPolicy",
        "WarningPolicy",
        "140.245.123.162",
        "ssh-key-2026-07-26.key",
    )
    violations = []
    for path in scan_targets:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for needle in forbidden_literals:
            if needle in text:
                violations.append(f"{path.relative_to(REPO_ROOT)}: {needle}")

    assert violations == []
