import base64
import binascii
import fnmatch
import hashlib
import hmac
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Iterator, List, Mapping, Optional, Sequence, Tuple

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_REMOTE_DIR = "/home/ubuntu/ahc-bot"
DEFAULT_SSH_PORT = 22

_USER_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_IPV6_RE = re.compile(r"^[0-9A-Fa-f:]+$")
_REMOTE_DIR_RE = re.compile(r"^/[A-Za-z0-9/_.-]+$")
_SHA256_B64_RE = re.compile(r"^[A-Za-z0-9+/]{43}$")

# Maps OpenSSH known_hosts key-type identifiers to permitted SSHv2 handshake
# HostKeyAlgorithms. Legacy SHA-1 'ssh-rsa' and 'ssh-dss' signatures are excluded.
_KEY_TYPE_TO_ALGORITHMS = {
    "ssh-ed25519": ("ssh-ed25519",),
    "ecdsa-sha2-nistp256": ("ecdsa-sha2-nistp256",),
    "ecdsa-sha2-nistp384": ("ecdsa-sha2-nistp384",),
    "ecdsa-sha2-nistp521": ("ecdsa-sha2-nistp521",),
    "sk-ssh-ed25519@openssh.com": ("sk-ssh-ed25519@openssh.com",),
    "sk-ecdsa-sha2-nistp256@openssh.com": ("sk-ecdsa-sha2-nistp256@openssh.com",),
    "ssh-rsa": ("rsa-sha2-512", "rsa-sha2-256"),
}

# Runtime cache files that may not exist on a clean git checkout and must never
# overwrite an existing live cache file on the remote production VM.
OPTIONAL_CACHE_PATHS = frozenset({"data/readiness_cache.json"})

PATHS_TO_SYNC = [
    ".gitignore",
    ".dockerignore",
    "Dockerfile",
    "docker-compose.yml",
    ".env.example",
    "pytest.ini",
    "requirements.txt",
    "PRIVACY.md",
    "TERMS.md",
    "config.py",
    "bot.py",
    "database.py",
    "db/__init__.py",
    "db/activity.py",
    "db/attendance.py",
    "db/audit.py",
    "db/connection.py",
    "db/guild_auction.py",
    "db/job_changes.py",
    "db/lineups.py",
    "db/members.py",
    "db/profiles.py",
    "db/settings.py",
    "db/threads.py",
    "db/voice.py",
    "db/outbox.py",
    "services/__init__.py",
    "services/ai_vision.py",
    "services/attendance_ocr.py",
    "services/auction_parser.py",
    "services/auth.py",
    "services/backup.py",
    "services/discord_utils.py",
    "services/gl_absent_sync.py",
    "services/image_utils.py",
    "services/loa_parser.py",
    "services/readiness_engine.py",
    "services/sheets.py",
    "services/sheets_engine/__init__.py",
    "services/sheets_engine/client.py",
    "services/sheets_engine/formatting.py",
    "services/sheets_queue.py",
    "services/storage.py",
    "services/supabase_service.py",
    "services/roster_reconciliation.py",
    "services/backup_service.py",
    "services/alert_service.py",
    "services/outbox_worker.py",
    "cogs/attendance.py",
    "cogs/backup_maintenance.py",
    "cogs/calamity_zone.py",
    "cogs/guild_auction.py",
    "cogs/leveling.py",
    "cogs/loa_desk.py",
    "cogs/lunaris_onboarding.py",
    "cogs/profile.py",
    "cogs/progress_submission.py",
    "cogs/temp_voice.py",
    "cogs/ticket_onboarding.py",
    "cogs/vc_audit.py",
    "cogs/storage_maintenance.py",
    "data/readiness_cache.json",
    "scripts/backup_database.py",
    "scripts/sync_sheet_db_to_supabase.py",
    "scripts/create_portal_otps_table.py",
    "scripts/restore_from_r2.py",
]


class DeploymentConfigError(ValueError):
    """Raised when SSH deployment environment configuration is missing or unsafe."""


class DeploymentManifestError(RuntimeError):
    """Raised when PATHS_TO_SYNC contains invalid, unsafe, or missing required files."""


class HostKeyVerificationError(RuntimeError):
    """Raised when the target SSH host key is unknown, revoked, malformed, or mismatched."""


@dataclass(frozen=True)
class SSHDeployConfig:
    ssh_target: str
    scp_host_target: str
    hostname: str
    port: int
    ssh_key_path: str
    remote_dir: str
    known_hosts_path: str
    pinned_fingerprints: Tuple[str, ...]

    @property
    def known_hosts_lookup_host(self) -> str:
        lower_host = self.hostname.lower()
        if self.port == 22:
            return lower_host
        return f"[{lower_host}]:{self.port}"


@dataclass(frozen=True)
class PinnedHostKeyEntry:
    line_number: int
    key_type: str
    key_base64: str
    fingerprint: str
    raw_line: str


@dataclass(frozen=True)
class VerifiedHostKeySet:
    lookup_host: str
    entries: Tuple[PinnedHostKeyEntry, ...]
    host_key_algorithms: Tuple[str, ...]


def is_protected_manifest_file(rel_path: str) -> bool:
    """
    Check whether a relative manifest path matches a protected environment configuration,
    secret credential, private key, or version control internal metadata directory.
    """
    norm = (rel_path or "").replace("\\", "/").strip().lower()
    base = os.path.basename(norm)
    parts = norm.split("/")
    if base == ".env.example":
        return False
    if base == ".env" or base.startswith(".env."):
        return True
    if any(p == ".git" for p in parts):
        return True
    if any(fnmatch.fnmatch(base, pat) for pat in ("*.pem", "*.key", "*.pfx", "*.p12", "id_*")):
        return True
    return False


def validate_deployment_manifest(
    project_root: str = PROJECT_ROOT,
    paths_to_sync: Sequence[str] = PATHS_TO_SYNC,
    optional_paths: Sequence[str] = tuple(OPTIONAL_CACHE_PATHS),
) -> List[Tuple[str, str]]:
    """
    Validate that every deployment manifest path is a safe relative path and that all
    required production files exist on disk before bundling or connecting.
    Rejects any protected environment file (.env, .env.*), private keys, credentials,
    and traversal/symlink paths that escape the project root.
    Returns a list of (rel_path, full_path) pairs present on disk.
    """
    if not paths_to_sync:
        raise DeploymentManifestError("PATHS_TO_SYNC cannot be empty.")

    optional_set = set(optional_paths)
    resolved_files: List[Tuple[str, str]] = []
    missing_required: List[str] = []
    real_root = os.path.realpath(project_root)

    for raw_rel in paths_to_sync:
        rel_path = (raw_rel or "").strip()
        if not rel_path or "\\" in rel_path or rel_path.startswith("/"):
            raise DeploymentManifestError(f"Invalid manifest path entry: '{raw_rel}'")
        segments = rel_path.split("/")
        if any(seg in ("", "..") for seg in segments):
            raise DeploymentManifestError(f"Unsafe path traversal in manifest entry: '{rel_path}'")
        if segments[0] in ("scratch", "archive"):
            raise DeploymentManifestError(
                f"Deleted legacy directory '{segments[0]}/' must not appear in PATHS_TO_SYNC: '{rel_path}'"
            )
        if is_protected_manifest_file(rel_path):
            raise DeploymentManifestError(
                f"Protected environment or credential file must never appear in deployment manifest: '{rel_path}'"
            )

        full_path = os.path.join(project_root, *segments)
        real_full = os.path.realpath(full_path)
        try:
            common = os.path.commonpath([real_root, real_full])
        except ValueError:
            common = ""
        if common != real_root or real_full == real_root:
            raise DeploymentManifestError(
                f"Manifest path '{rel_path}' escapes project root boundary via traversal or link."
            )

        if os.path.isfile(full_path):
            resolved_files.append((rel_path, full_path))
        elif rel_path not in optional_set:
            missing_required.append(rel_path)

    if missing_required:
        raise DeploymentManifestError(
            f"Missing required deployment files on disk: {', '.join(missing_required)}"
        )

    return resolved_files


def validate_deployment_archive(tar_path: str, project_root: str = PROJECT_ROOT) -> None:
    """
    Inspect every member in the constructed tarball archive before transmission.
    Guarantees no protected environment file (.env, .env.*), private key, git metadata,
    directory traversal (..), absolute path, or escaping symlink/hardlink is present.
    """
    if not os.path.isfile(tar_path) or os.path.getsize(tar_path) == 0:
        raise DeploymentManifestError("Deployment bundle archive is missing or empty.")

    with tarfile.open(tar_path, "r:gz") as tar:
        for member in tar.getmembers():
            name = (member.name or "").replace("\\", "/").strip()
            if not name or name.startswith("/") or "\\" in member.name:
                raise DeploymentManifestError(f"Archive member has invalid or absolute path: '{member.name}'")
            segments = name.split("/")
            if any(seg in ("", "..") for seg in segments):
                raise DeploymentManifestError(f"Archive member contains directory traversal: '{member.name}'")
            if is_protected_manifest_file(name):
                raise DeploymentManifestError(f"Archive contains forbidden protected file: '{name}'")
            if member.issym() or member.islnk():
                link = (member.linkname or "").replace("\\", "/").strip()
                if link.startswith("/") or ":" in link:
                    raise DeploymentManifestError(f"Archive link target is absolute: '{member.name}' -> '{link}'")
                link_segments = link.split("/")
                if any(seg == ".." for seg in link_segments):
                    depth = len(segments) - 1
                    ups = link_segments.count("..")
                    if ups > depth:
                        raise DeploymentManifestError(
                            f"Archive link escapes root boundary: '{member.name}' -> '{link}'"
                        )


def build_pre_deploy_backup_command(remote_dir: str, ts: str) -> str:
    """
    Build a remote shell command that creates required directories and performs a verified,
    atomic online SQLite backup using sqlite3.Connection.backup() + PRAGMA integrity_check.
    """
    backup_filename = f"onboarding.db.pre_deploy_{ts}"
    py_script = (
        "import os, sqlite3, sys, tempfile; "
        f"rdir = {remote_dir!r}; "
        f"bname = {backup_filename!r}; "
        "src = os.path.join(rdir, 'onboarding.db'); "
        "bdir = os.path.join(rdir, 'backups'); "
        "os.makedirs(bdir, exist_ok=True); "
        "os.path.isfile(src) and os.path.getsize(src) > 0 or sys.exit('ERROR: Source onboarding.db missing or 0 bytes'); "
        "dst = os.path.join(bdir, bname); "
        "not os.path.exists(dst) or sys.exit(f'ERROR: Backup target already exists: {dst}'); "
        "fd, tmp = tempfile.mkstemp(prefix=f'.{bname}.tmp_', suffix='.db', dir=bdir); "
        "os.close(fd); "
        "sconn = sqlite3.connect(src, timeout=30.0); "
        "dconn = sqlite3.connect(tmp, timeout=30.0); "
        "sconn.backup(dconn, pages=100, sleep=0.05); "
        "rows = dconn.execute('PRAGMA integrity_check;').fetchall(); "
        "dconn.close(); sconn.close(); "
        "(rows and all(r[0] == 'ok' for r in rows) and os.path.getsize(tmp) > 0) or (os.remove(tmp), sys.exit('ERROR: SQLite backup failed PRAGMA integrity_check')); "
        "os.replace(tmp, dst); "
        "print(dst)"
    )
    return (
        f"mkdir -p {remote_dir}/backups {remote_dir}/data {remote_dir}/api && "
        f"PY_BIN={remote_dir}/venv/bin/python; "
        f'if [ ! -x "$PY_BIN" ]; then PY_BIN=python3; fi; '
        f'"$PY_BIN" -c "{py_script}" && '
        f"ls -lh {remote_dir}/backups/{backup_filename}"
    )


def build_extract_command(remote_tar: str, remote_dir: str) -> str:
    """
    Extract the deployment bundle into remote_dir without overwriting an existing live
    production data/readiness_cache.json file or any remote production .env* file.
    """
    return (
        f"if [ -f {remote_dir}/data/readiness_cache.json ]; then "
        f"tar -xzf {remote_tar} -C {remote_dir} --exclude=.env* --exclude=data/readiness_cache.json; "
        f"else "
        f"tar -xzf {remote_tar} -C {remote_dir} --exclude=.env*; "
        f"fi && rm -f {remote_tar}"
    )


def build_health_probe_command(remote_dir: str, service_name: str = "ahc-bot", probe_seconds: int = 15) -> str:
    """
    Build a remote python command that actively monitors PM2 process stability
    over probe_seconds (confirming status == 'online' and restart counter stability).
    """
    # Emitted as real multi-line Python: a `while` block cannot be collapsed onto a
    # single `;`-separated line, so the script is newline-joined instead. The body is
    # safe to embed verbatim inside the double-quoted `-c "..."` shell argument because
    # it contains no double quotes, backslashes, `$`, or backticks.
    probe_script = "\n".join(
        [
            "import json, subprocess, time, sys",
            f"svc = {service_name!r}",
            f"duration = {probe_seconds!r}",
            "start_t = time.time()",
            "initial_restarts = None",
            "while time.time() - start_t < duration:",
            "    time.sleep(3)",
            "    try:",
            "        out = subprocess.check_output(['pm2', 'jlist']).decode('utf-8')",
            "        procs = json.loads(out)",
            "    except Exception as e:",
            "        sys.exit(f'ERROR: Failed reading pm2 jlist: {e}')",
            "    target = next((p for p in procs if p.get('name') == svc), None)",
            "    if not target:",
            "        sys.exit(f'ERROR: Service {svc} not found in pm2')",
            "    status = target.get('pm2_env', {}).get('status')",
            "    restarts = target.get('pm2_env', {}).get('restart_time', 0)",
            "    if initial_restarts is None:",
            "        initial_restarts = restarts",
            "    if status != 'online':",
            "        sys.exit(f'ERROR: Service {svc} status is {status} (expected online)')",
            "    if restarts > initial_restarts:",
            "        sys.exit(f'ERROR: Service {svc} is crash-looping (restarts: {initial_restarts} -> {restarts})')",
            "print(f'Service {svc} verified online and stable over {duration}s')",
            "sys.exit(0)",
        ]
    )
    return (
        f"PY_BIN={remote_dir}/venv/bin/python; "
        f'if [ ! -x "$PY_BIN" ]; then PY_BIN=python3; fi; '
        f'"$PY_BIN" -c "{probe_script}"'
    )


def build_rollback_command(remote_dir: str, backup_filename: str) -> str:
    """
    Builds a remote shell command to safely roll back the database from the pre-deploy backup
    and restart PM2 to ensure the bot returns to a known-healthy operational state.
    """
    return (
        f"pm2 stop ahc-bot && "
        f"cp -f {remote_dir}/backups/{backup_filename} {remote_dir}/onboarding.db && "
        f"if [ -f {remote_dir}/data/onboarding.db ]; then cp -f {remote_dir}/backups/{backup_filename} {remote_dir}/data/onboarding.db; fi && "
        f"pm2 restart ahc-bot && sleep 3 && pm2 status"
    )


def normalize_sha256_fingerprint(raw_fp: str) -> str:
    """Validate and canonicalize an OpenSSH SHA256:<base64> public-key fingerprint."""
    token = raw_fp.strip()
    if not token.startswith("SHA256:"):
        raise HostKeyVerificationError(
            "ORACLE_SSH_HOST_KEY_FINGERPRINT must use canonical 'SHA256:<base64>' format."
        )
    b64_part = token[len("SHA256:") :].rstrip("=")
    if not _SHA256_B64_RE.fullmatch(b64_part):
        raise HostKeyVerificationError(
            "Invalid SHA256 SSH host-key fingerprint encoding or length."
        )
    try:
        decoded = base64.b64decode(b64_part + "=", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HostKeyVerificationError("Malformed base64 in SSH host-key fingerprint.") from exc

    if len(decoded) != 32:
        raise HostKeyVerificationError("SHA256 SSH host-key fingerprint must decode to 32 bytes.")

    canonical_b64 = base64.b64encode(decoded).decode("ascii").rstrip("=")
    if canonical_b64 != b64_part:
        raise HostKeyVerificationError(
            "Non-canonical base64 padding bits in SSH host-key fingerprint."
        )
    return f"SHA256:{canonical_b64}"


def parse_ssh_target(raw_target: str) -> Tuple[Optional[str], str, str, str]:
    """Parse and validate '[user@]host' into (user, hostname, ssh_target, scp_host_target)."""
    value = (raw_target or "").strip()
    if not value:
        raise DeploymentConfigError(
            "Missing target host: set ORACLE_SSH_HOST (or ORACLE_VM_HOST) in the environment."
        )
    if "<" in value or ">" in value or any(ch.isspace() for ch in value):
        raise DeploymentConfigError(
            "Invalid ORACLE_SSH_HOST value: placeholder tokens and whitespace are forbidden."
        )
    if value.startswith("-"):
        raise DeploymentConfigError("Invalid ORACLE_SSH_HOST: leading '-' is forbidden.")

    user: Optional[str] = None
    host_part = value
    if "@" in value:
        user, host_part = value.rsplit("@", 1)
        if not user or user.startswith("-") or not _USER_RE.fullmatch(user):
            raise DeploymentConfigError("Invalid SSH username in ORACLE_SSH_HOST.")

    if host_part.startswith("[") and host_part.endswith("]"):
        hostname = host_part[1:-1]
        if not hostname or ":" not in hostname or not _IPV6_RE.fullmatch(hostname):
            raise DeploymentConfigError("Invalid bracketed IPv6 address in ORACLE_SSH_HOST.")
    elif ":" in host_part:
        if not _IPV6_RE.fullmatch(host_part):
            raise DeploymentConfigError(
                "Invalid host in ORACLE_SSH_HOST (use ORACLE_SSH_PORT for custom SSH ports)."
            )
        hostname = host_part
    else:
        if not host_part or host_part.startswith("-") or not _HOSTNAME_RE.fullmatch(host_part):
            raise DeploymentConfigError("Invalid hostname or IPv4 address in ORACLE_SSH_HOST.")
        hostname = host_part

    ssh_target = f"{user}@{hostname}" if user else hostname
    if ":" in hostname:
        scp_host_target = f"{user}@[{hostname}]" if user else f"[{hostname}]"
    else:
        scp_host_target = ssh_target

    return user, hostname, ssh_target, scp_host_target


def load_ssh_config(env: Optional[Mapping[str, str]] = None) -> SSHDeployConfig:
    """Load and validate deployment SSH configuration exclusively from environment variables."""
    source = os.environ if env is None else env

    raw_host = (source.get("ORACLE_SSH_HOST") or source.get("ORACLE_VM_HOST") or "").strip()
    _, hostname, ssh_target, scp_host_target = parse_ssh_target(raw_host)

    raw_key = (source.get("ORACLE_SSH_KEY") or source.get("ORACLE_SSH_KEY_PATH") or "").strip()
    if not raw_key:
        raise DeploymentConfigError(
            "Missing SSH private key path: set ORACLE_SSH_KEY (or ORACLE_SSH_KEY_PATH)."
        )
    if "<" in raw_key or ">" in raw_key or raw_key.startswith("-"):
        raise DeploymentConfigError("Invalid ORACLE_SSH_KEY path.")
    ssh_key_path = os.path.abspath(os.path.expanduser(raw_key))
    if not os.path.isfile(ssh_key_path):
        raise DeploymentConfigError(f"Configured ORACLE_SSH_KEY file does not exist: {ssh_key_path}")

    raw_port = (source.get("ORACLE_SSH_PORT") or str(DEFAULT_SSH_PORT)).strip()
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise DeploymentConfigError("ORACLE_SSH_PORT must be a valid integer.") from exc
    if not (1 <= port <= 65535):
        raise DeploymentConfigError("ORACLE_SSH_PORT must be between 1 and 65535.")

    remote_dir = (source.get("ORACLE_REMOTE_DIR") or DEFAULT_REMOTE_DIR).strip()
    if remote_dir == "/" or ".." in remote_dir.split("/") or not _REMOTE_DIR_RE.fullmatch(remote_dir):
        raise DeploymentConfigError(
            "ORACLE_REMOTE_DIR must be a safe, normalized absolute POSIX directory path."
        )

    raw_known_hosts = (source.get("ORACLE_SSH_KNOWN_HOSTS") or "").strip()
    if raw_known_hosts:
        if raw_known_hosts.startswith("-"):
            raise DeploymentConfigError("Invalid ORACLE_SSH_KNOWN_HOSTS path.")
        known_hosts_path = os.path.abspath(os.path.expanduser(raw_known_hosts))
    else:
        known_hosts_path = os.path.abspath(os.path.expanduser("~/.ssh/known_hosts"))

    raw_fp_env = (source.get("ORACLE_SSH_HOST_KEY_FINGERPRINT") or "").strip()
    pinned_fps: List[str] = []
    if raw_fp_env:
        tokens = [tok.strip() for tok in raw_fp_env.split(",") if tok.strip()]
        if not tokens:
            raise HostKeyVerificationError("ORACLE_SSH_HOST_KEY_FINGERPRINT cannot be blank.")
        for tok in tokens:
            norm = normalize_sha256_fingerprint(tok)
            if norm not in pinned_fps:
                pinned_fps.append(norm)

    return SSHDeployConfig(
        ssh_target=ssh_target,
        scp_host_target=scp_host_target,
        hostname=hostname,
        port=port,
        ssh_key_path=ssh_key_path,
        remote_dir=remote_dir.rstrip("/"),
        known_hosts_path=known_hosts_path,
        pinned_fingerprints=tuple(pinned_fps),
    )


def compute_openssh_sha256_fingerprint(declared_key_type: str, key_b64: str) -> str:
    """Validate an SSH public-key wire blob and return its canonical SHA256:<base64> fingerprint."""
    if declared_key_type not in _KEY_TYPE_TO_ALGORITHMS:
        raise HostKeyVerificationError(
            f"Unsupported or weak SSH host-key algorithm '{declared_key_type}'."
        )
    try:
        blob = base64.b64decode(key_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HostKeyVerificationError("Malformed base64 SSH host key in known_hosts.") from exc

    if len(blob) < 8:
        raise HostKeyVerificationError("Truncated SSH public-key wire payload in known_hosts.")

    type_len = int.from_bytes(blob[:4], "big")
    if type_len <= 0 or (4 + type_len) >= len(blob):
        raise HostKeyVerificationError("Invalid SSH public-key header length in known_hosts.")

    try:
        embedded_type = blob[4 : 4 + type_len].decode("ascii")
    except UnicodeDecodeError as exc:
        raise HostKeyVerificationError("Non-ASCII key type inside SSH public-key blob.") from exc

    if embedded_type != declared_key_type:
        raise HostKeyVerificationError(
            f"SSH host-key blob type '{embedded_type}' does not match declared type '{declared_key_type}'."
        )

    digest = hashlib.sha256(blob).digest()
    fp_b64 = base64.b64encode(digest).decode("ascii").rstrip("=")
    return f"SHA256:{fp_b64}"


def _host_field_matches(host_field: str, lookup_host: str, line_number: int) -> bool:
    """Match a known_hosts hostnames column against lookup_host (plaintext or |1| HMAC-SHA1)."""
    if host_field.startswith("|1|"):
        parts = host_field.split("|")
        if len(parts) != 4 or not parts[2] or not parts[3]:
            raise HostKeyVerificationError(
                f"Malformed hashed host entry in known_hosts at line {line_number}."
            )
        try:
            salt = base64.b64decode(parts[2], validate=True)
            expected_mac = base64.b64decode(parts[3], validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HostKeyVerificationError(
                f"Invalid base64 in hashed known_hosts entry at line {line_number}."
            ) from exc
        if len(expected_mac) != 20:
            raise HostKeyVerificationError(
                f"Invalid HMAC-SHA1 digest length in known_hosts at line {line_number}."
            )
        actual_mac = hmac.new(salt, lookup_host.encode("utf-8"), hashlib.sha1).digest()
        return hmac.compare_digest(actual_mac, expected_mac)

    if host_field.startswith("|"):
        raise HostKeyVerificationError(
            f"Unsupported hashed known_hosts magic prefix at line {line_number}."
        )

    matched_positive = False
    for raw_pat in host_field.split(","):
        if not raw_pat:
            continue
        if raw_pat.startswith("!"):
            neg_pat = raw_pat[1:].lower()
            if neg_pat and fnmatch.fnmatchcase(lookup_host, neg_pat):
                return False
            continue

        pat_lower = raw_pat.lower()
        if "*" in pat_lower or "?" in pat_lower:
            if fnmatch.fnmatchcase(lookup_host, pat_lower):
                raise HostKeyVerificationError(
                    f"Wildcard host pattern '{raw_pat}' at line {line_number} is forbidden "
                    "for production SSH host-key pinning; pin the exact host or IP."
                )
            continue

        if pat_lower == lookup_host:
            matched_positive = True

    return matched_positive


def verify_pinned_host_keys(config: SSHDeployConfig) -> VerifiedHostKeySet:
    """Verify that config.known_hosts_path contains trusted, non-revoked keys for the target host."""
    kh_path = config.known_hosts_path
    if not os.path.isfile(kh_path):
        raise HostKeyVerificationError(
            f"SSH known_hosts file not found at '{kh_path}'. "
            "Populate the verified Oracle VM host key before deploying."
        )

    lookup_host = config.known_hosts_lookup_host
    matched_entries: List[PinnedHostKeyEntry] = []

    with open(kh_path, "r", encoding="utf-8") as fh:
        for idx, raw_line in enumerate(fh, start=1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue

            parts = stripped.split()
            if parts[0].startswith("@"):
                marker = parts[0]
                if len(parts) < 4:
                    raise HostKeyVerificationError(
                        f"Malformed '{marker}' directive in known_hosts at line {idx}."
                    )
                host_field, key_type, key_b64 = parts[1], parts[2], parts[3]
                if not _host_field_matches(host_field, lookup_host, idx):
                    continue
                if marker == "@revoked":
                    raise HostKeyVerificationError(
                        f"SSH host key for '{lookup_host}' is marked @revoked in '{kh_path}' (line {idx})."
                    )
                raise HostKeyVerificationError(
                    f"Unsupported known_hosts marker '{marker}' for '{lookup_host}' at line {idx}; "
                    "pin the direct host public key."
                )

            if not _host_field_matches(parts[0], lookup_host, idx):
                continue

            if len(parts) < 3:
                raise HostKeyVerificationError(
                    f"Malformed known_hosts entry for '{lookup_host}' at line {idx}."
                )

            key_type, key_b64 = parts[1], parts[2]
            fp = compute_openssh_sha256_fingerprint(key_type, key_b64)
            canonical_line = f"{lookup_host} {key_type} {key_b64}"
            matched_entries.append(
                PinnedHostKeyEntry(
                    line_number=idx,
                    key_type=key_type,
                    key_base64=key_b64,
                    fingerprint=fp,
                    raw_line=canonical_line,
                )
            )

    if not matched_entries:
        raise HostKeyVerificationError(
            f"Unknown SSH host '{lookup_host}': no verified host key found in '{kh_path}'. "
            "Automatic trust of unknown SSH host keys is strictly disabled."
        )

    selected_entries = matched_entries
    if config.pinned_fingerprints:
        pinned_set = set(config.pinned_fingerprints)
        pin_matched = [entry for entry in matched_entries if entry.fingerprint in pinned_set]
        found_fps = {entry.fingerprint for entry in matched_entries}

        missing_pins = [fp for fp in config.pinned_fingerprints if fp not in found_fps]
        if missing_pins or not pin_matched:
            raise HostKeyVerificationError(
                f"SSH host-key fingerprint mismatch for '{lookup_host}': "
                f"expected {', '.join(config.pinned_fingerprints)}, "
                f"found {', '.join(sorted(found_fps))} in '{kh_path}'."
            )

        pinned_types = {entry.key_type for entry in pin_matched}
        conflicting = [
            entry
            for entry in matched_entries
            if entry.key_type in pinned_types and entry.fingerprint not in pinned_set
        ]
        if conflicting:
            raise HostKeyVerificationError(
                f"Conflicting unpinned '{conflicting[0].key_type}' host key detected for "
                f"'{lookup_host}' in '{kh_path}' (line {conflicting[0].line_number})."
            )
        selected_entries = pin_matched

    algorithms: List[str] = []
    for entry in selected_entries:
        for alg in _KEY_TYPE_TO_ALGORITHMS[entry.key_type]:
            if alg not in algorithms:
                algorithms.append(alg)

    return VerifiedHostKeySet(
        lookup_host=lookup_host,
        entries=tuple(selected_entries),
        host_key_algorithms=tuple(algorithms),
    )


@contextmanager
def _isolated_known_hosts_file(verified: VerifiedHostKeySet) -> Iterator[str]:
    """Write ONLY the verified host-key entries to a temporary 0600 UserKnownHostsFile."""
    fd, temp_path = tempfile.mkstemp(prefix="ahc_verified_known_hosts_", text=True)
    try:
        try:
            os.chmod(temp_path, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            for entry in verified.entries:
                fh.write(f"{entry.raw_line}\n")
        yield temp_path
    finally:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def _format_openssh_known_hosts_opt(known_hosts_file: str) -> str:
    normalized = known_hosts_file.replace("\\", "/")
    return f'UserKnownHostsFile="{normalized}"'


def _common_openssh_security_args(
    config: SSHDeployConfig,
    verified_known_hosts_file: str,
    host_key_algorithms: Sequence[str],
) -> List[str]:
    args = [
        "-i",
        config.ssh_key_path,
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "UpdateHostKeys=no",
        "-o",
        "GlobalKnownHostsFile=none",
        "-o",
        _format_openssh_known_hosts_opt(verified_known_hosts_file),
        "-o",
        f"HostKeyAlgorithms={','.join(host_key_algorithms)}",
        "-o",
        "ConnectTimeout=15",
    ]
    return args


def build_ssh_command(
    remote_cmd: str,
    config: SSHDeployConfig,
    verified_known_hosts_file: str,
    host_key_algorithms: Sequence[str],
) -> List[str]:
    cmd = ["ssh"]
    if config.port != 22:
        cmd.extend(["-p", str(config.port)])
    cmd.extend(_common_openssh_security_args(config, verified_known_hosts_file, host_key_algorithms))
    cmd.extend(["--", config.ssh_target, remote_cmd])
    return cmd


def build_scp_command(
    local_path: str,
    remote_path: str,
    config: SSHDeployConfig,
    verified_known_hosts_file: str,
    host_key_algorithms: Sequence[str],
) -> List[str]:
    cmd = ["scp"]
    if config.port != 22:
        cmd.extend(["-P", str(config.port)])
    cmd.extend(_common_openssh_security_args(config, verified_known_hosts_file, host_key_algorithms))
    cmd.extend(["--", local_path, f"{config.scp_host_target}:{remote_path}"])
    return cmd


def _is_handshake_host_key_error(stderr_text: str) -> bool:
    lowered = (stderr_text or "").lower()
    indicators = (
        "remote host identification has changed",
        "host key verification failed",
        "offending ed25519 key",
        "offending ecdsa key",
        "offending rsa key",
        "no matching host key type found",
    )
    return any(tok in lowered for tok in indicators)


def run_ssh(
    remote_cmd: str,
    *,
    config: Optional[SSHDeployConfig] = None,
    verified_known_hosts_file: Optional[str] = None,
    host_key_algorithms: Optional[Sequence[str]] = None,
) -> subprocess.CompletedProcess:
    """Execute a remote command over SSH with mandatory strict host-key verification."""
    resolved_config = load_ssh_config() if config is None else config
    if verified_known_hosts_file is not None and host_key_algorithms is not None:
        cmd = build_ssh_command(
            remote_cmd, resolved_config, verified_known_hosts_file, host_key_algorithms
        )
        return subprocess.run(cmd, capture_output=True, text=True)

    verified = verify_pinned_host_keys(resolved_config)
    with _isolated_known_hosts_file(verified) as isolated_kh:
        cmd = build_ssh_command(
            remote_cmd, resolved_config, isolated_kh, verified.host_key_algorithms
        )
        return subprocess.run(cmd, capture_output=True, text=True)


def run_scp(
    local_path: str,
    remote_path: str,
    *,
    config: Optional[SSHDeployConfig] = None,
    verified_known_hosts_file: Optional[str] = None,
    host_key_algorithms: Optional[Sequence[str]] = None,
) -> subprocess.CompletedProcess:
    """Upload a local file via SCP with mandatory strict host-key verification."""
    resolved_config = load_ssh_config() if config is None else config
    if verified_known_hosts_file is not None and host_key_algorithms is not None:
        cmd = build_scp_command(
            local_path, remote_path, resolved_config, verified_known_hosts_file, host_key_algorithms
        )
        return subprocess.run(cmd, capture_output=True, text=True)

    verified = verify_pinned_host_keys(resolved_config)
    with _isolated_known_hosts_file(verified) as isolated_kh:
        cmd = build_scp_command(
            local_path, remote_path, resolved_config, isolated_kh, verified.host_key_algorithms
        )
        return subprocess.run(cmd, capture_output=True, text=True)


def deploy(env: Optional[Mapping[str, str]] = None, dry_run: bool = True) -> bool:
    try:
        config = load_ssh_config(env=env)
        verified_keys = verify_pinned_host_keys(config)
        verified_manifest = validate_deployment_manifest(PROJECT_ROOT, PATHS_TO_SYNC)
    except (DeploymentConfigError, DeploymentManifestError, HostKeyVerificationError) as exc:
        print(f"SECURITY / CONFIGURATION ERROR — Deployment aborted before SSH connection: {exc}")
        return False

    remote_dir = config.remote_dir
    print(
        f"=== Deploying to Oracle Cloud VM ({config.ssh_target}:{remote_dir}, "
        f"pinned keys={len(verified_keys.entries)}) ==="
    )

    # Bundle files into a temporary tar.gz archive and validate all archive entries
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tmp:
        tar_path = tmp.name

    try:
        print(f"\nBundling and validating {len(verified_manifest)} production files...")
        with tarfile.open(tar_path, "w:gz") as tar:
            for rel_path, full_path in verified_manifest:
                tar.add(full_path, arcname=rel_path)
            tests_dir = os.path.join(PROJECT_ROOT, "tests")
            if os.path.exists(tests_dir):
                for fname in sorted(os.listdir(tests_dir)):
                    if fname.endswith(".py"):
                        tar.add(os.path.join(tests_dir, fname), arcname=f"tests/{fname}")

        validate_deployment_archive(tar_path, PROJECT_ROOT)

        if dry_run:
            print("[DRY RUN] Manifest validation, archive bundling, and archive integrity checks passed.")
            print(f"[DRY RUN] Would deploy {len(verified_manifest)} verified production files.")
            print(f"[DRY RUN] Target: {config.ssh_target}:{remote_dir}")
            print("[DRY RUN] Protected files verified excluded (.env*, credentials, private keys).")
            print("[DRY RUN] No remote operations, network mutations, or service restarts performed.")
            return True

        with _isolated_known_hosts_file(verified_keys) as isolated_kh:
            kh_algs = verified_keys.host_key_algorithms

            # 1. Pre-deploy remote online SQLite backup (sqlite3.backup() + PRAGMA integrity_check)
            pre_cmd = build_pre_deploy_backup_command(remote_dir, ts)
            print("\n[1/5] Creating verified remote online SQLite backup...")
            res_pre = run_ssh(
                pre_cmd,
                config=config,
                verified_known_hosts_file=isolated_kh,
                host_key_algorithms=kh_algs,
            )
            if res_pre.returncode != 0:
                if _is_handshake_host_key_error(res_pre.stderr):
                    print(
                        "CRITICAL SECURITY ERROR: Remote SSH host key verification failed during "
                        f"handshake (possible MITM or unverified host key change): {res_pre.stderr}"
                    )
                else:
                    print(f"ERROR during pre-deploy backup: {res_pre.stderr or res_pre.stdout}")
                return False
            print(f"  Backup created: {res_pre.stdout.strip()}")

            # 2. Upload and extract archive on remote VM
            print(f"\n[2/5] Uploading bundle to {config.ssh_target} and extracting into {remote_dir}...")
            remote_tar = f"/tmp/ahc_deploy_{ts}.tar.gz"
            res_scp = run_scp(
                tar_path,
                remote_tar,
                config=config,
                verified_known_hosts_file=isolated_kh,
                host_key_algorithms=kh_algs,
            )
            if res_scp.returncode != 0:
                if _is_handshake_host_key_error(res_scp.stderr):
                    print(
                        "CRITICAL SECURITY ERROR: SCP host key verification failed during "
                        f"upload: {res_scp.stderr}"
                    )
                else:
                    print(f"ERROR uploading bundle: {res_scp.stderr}")
                return False

            extract_cmd = build_extract_command(remote_tar, remote_dir)
            res_ext = run_ssh(
                extract_cmd,
                config=config,
                verified_known_hosts_file=isolated_kh,
                host_key_algorithms=kh_algs,
            )
            if res_ext.returncode != 0:
                print(f"ERROR extracting bundle: {res_ext.stderr}")
                return False
            print("  All production files extracted cleanly!")

            # 3. Sync Python dependencies
            print("\n[3/5] Checking and installing Python dependencies...")
            res_pip = run_ssh(
                f"cd {remote_dir} && ./venv/bin/pip install -q -r requirements.txt",
                config=config,
                verified_known_hosts_file=isolated_kh,
                host_key_algorithms=kh_algs,
            )
            if res_pip.returncode != 0:
                print(f"WARNING: pip install returned non-zero code: {res_pip.stderr}")
            else:
                print("  Python virtual environment dependencies verified!")

            # 4. Restart PM2 services
            print("\n[4/5] Restarting PM2 service (ahc-bot)...")
            res_pm2 = run_ssh(
                "pm2 restart ahc-bot && sleep 3 && pm2 status",
                config=config,
                verified_known_hosts_file=isolated_kh,
                host_key_algorithms=kh_algs,
            )
            print(res_pm2.stdout)
            if res_pm2.stderr:
                print("PM2 stderr:", res_pm2.stderr)

            backup_name = f"onboarding.db.pre_deploy_{ts}"
            if res_pm2.returncode != 0:
                print(f"🚨 PM2 restart failed (code {res_pm2.returncode}). Initiating automated rollback...")
                rb_cmd = build_rollback_command(remote_dir, backup_name)
                res_rb = run_ssh(
                    rb_cmd,
                    config=config,
                    verified_known_hosts_file=isolated_kh,
                    host_key_algorithms=kh_algs,
                )
                print("Rollback output:", res_rb.stdout or res_rb.stderr)
                return False

            # 5. Active service stability probe & automated rollback
            print("\n[5/5] Actively probing service stability over 15 seconds...")
            probe_cmd = build_health_probe_command(remote_dir, service_name="ahc-bot", probe_seconds=15)
            res_probe = run_ssh(
                probe_cmd,
                config=config,
                verified_known_hosts_file=isolated_kh,
                host_key_algorithms=kh_algs,
            )
            if res_probe.returncode != 0:
                print(f"🚨 CRITICAL: Service stability probe failed: {res_probe.stderr or res_probe.stdout}")
                print(f"Initiating automated rollback to pre-deploy backup {backup_name}...")
                rb_cmd = build_rollback_command(remote_dir, backup_name)
                res_rb = run_ssh(
                    rb_cmd,
                    config=config,
                    verified_known_hosts_file=isolated_kh,
                    host_key_algorithms=kh_algs,
                )
                print("Rollback output:", res_rb.stdout or res_rb.stderr)
                return False

            print(f"  {res_probe.stdout.strip()}")
            print(f"\n🎉 Deployment to {config.ssh_target}:{remote_dir} completed successfully and verified stable!")
            return True
    finally:
        if os.path.exists(tar_path):
            os.remove(tar_path)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Deploy AHC bot to Oracle Cloud VM.")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Execute live deployment to Oracle VM (default is dry-run)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate manifest and configuration without making remote changes.",
    )
    args = parser.parse_args()
    dry_run = args.dry_run or not args.apply
    if dry_run:
        print("🛡️ Executing deployment in DRY-RUN mode. Zero remote SSH/SCP mutations. Pass --apply to deploy.")
    ok = deploy(dry_run=dry_run)
    sys.exit(0 if ok else 1)
