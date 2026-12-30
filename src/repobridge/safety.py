"""Find content that should not be published: secrets, keys and oversized files.

BLOCK is for content that is practically certain to be a secret, or that GitHub refuses. It
cannot be published from RepoBridge. WARN is for content that needs a person to look at it.
Reports name the kind of secret and the line, never the secret itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import IntEnum
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

MIB = 1024 * 1024
LARGE_FILE = 50 * MIB  # GitHub warns above this
MAX_FILE = 100 * MIB  # GitHub refuses above this
SCAN_LIMIT = 20 * MIB  # Content above this is not read


class Level(IntEnum):
    OK = 0
    WARN = 1
    BLOCK = 2


@dataclass(frozen=True)
class Finding:
    level: Level
    reason: str


SAFE_ENV_ENDINGS = (".example", ".sample", ".template", ".dist", ".defaults", ".schema")

BLOCKED_NAMES = {
    "Private SSH key": ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "*.ppk"),
    "Key or certificate store": ("*.pfx", "*.p12", "*.jks", "*.keystore", "*.kdbx"),
    "Saved credentials": (".git-credentials", ".netrc", "_netrc", ".pgpass", "wallet.dat"),
    "Terraform state, which stores secrets as plain text": ("*.tfstate", "*.tfstate.backup"),
}
WARNED_NAMES = {
    "Name suggests credentials": (
        "credentials", "credentials.*", "secrets.*", "secret.*", "*_secrets.h", "client_secret*.json",
        "service-account*.json", "serviceaccount*.json", "*.tfvars", "local.settings.json",
        "google-services.json", "googleservice-info.plist", ".htpasswd", ".npmrc", ".pypirc",
        "wifi_credentials.*", "passwords.*", "*.ovpn"),
    "May contain a private key": ("*.pem", "*.key"),
    "Database file, which may hold personal data": ("*.sqlite", "*.sqlite3", "*.db", "*.mdb", "*.accdb"),
}

_BLOCKED_CONTENT = (
    ("Private key", rb"-----BEGIN (?:[A-Z]{2,9} ){0,2}PRIVATE KEY(?: BLOCK)?-----(?:\s|\\[nr]|[\"'+,]){1,20}"
                    rb"[A-Za-z0-9+/=:, -]{16}"),
    ("GitHub token", rb"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{60})"),
    ("GitLab token", rb"\bglpat-[A-Za-z0-9_-]{20}"),
    ("AWS access key", rb"\b(?:AKIA|ASIA)(?![A-Z0-9]{9}EXAMPLE)[A-Z2-7]{16}\b"),
    ("Anthropic API key", rb"\bsk-ant-[A-Za-z0-9_-]{30}"),
    ("OpenAI API key", rb"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,120}T3BlbkFJ[A-Za-z0-9_-]{20}"),
    ("Groq API key", rb"\bgsk_[A-Za-z0-9]{48}"),
    ("NVIDIA API key", rb"\bnvapi-[A-Za-z0-9_-]{48}"),
    ("Hugging Face token", rb"\bhf_[A-Za-z]{34}\b"),
    ("Slack token", rb"\bxox[abprs]-[0-9]{8,14}-[A-Za-z0-9-]{16}"),
    ("Stripe live key", rb"\b[sr]k_live_[A-Za-z0-9]{24}"),
    ("SendGrid key", rb"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"),
    ("npm token", rb"\bnpm_[A-Za-z0-9]{36}\b"),
    ("PyPI token", rb"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50}"),
    ("Telegram bot token", rb"\b[0-9]{8,10}:AA[A-Za-z0-9_-]{33}\b"),
    ("Azure storage key", rb"AccountKey=[A-Za-z0-9+/]{86}=="),
)
_WARNED_CONTENT = (
    ("Possible Google API key", rb"\bAIza[A-Za-z0-9_-]{35}"),
    ("Possible API key", rb"\bsk-[A-Za-z0-9]{40}"),
    ("Possible access token", rb"\beyJ[A-Za-z0-9_-]{15,500}\.eyJ[A-Za-z0-9_-]{15,2000}\.[A-Za-z0-9_-]{20}"),
    ("Possible Wi-Fi password", rb"WiFi\.begin\(\s{0,8}\"[^\"\r\n]{1,32}\"\s{0,8},\s{0,8}\"[^\"\r\n]{8,63}\""),
)
_ASSIGNED = re.compile(
    rb"(?i)(?:passw(?:or)?d|passwd|secret|api_?key|apikey|access_?key|auth_?token|access_?token|bot_?token"
    rb"|private_?key|wifi_?pass|_pass)[A-Za-z0-9_]{0,24}[\"']?(?:\[[0-9]{0,4}\])?\s{0,8}(?::=|=>|[:=])\s{0,8}"
    rb"[\"']([^\"'\r\n]{6,200})[\"']")
_ENV_ASSIGNED = re.compile(
    rb"(?im)^[ \t]{0,8}(?:export[ \t]{1,4})?[A-Z0-9_]{0,40}(?:PASSWORD|SECRET|API_?KEY|TOKEN)[A-Z0-9_]{0,24}"
    rb"[ \t]{0,4}=[ \t]{0,4}([^\s\"'#$<{(]{8,200})[ \t]{0,8}\r?$")
_URL_PASSWORD = re.compile(rb"\b[a-z][a-z0-9+.-]{2,20}://[^\s:/@\"'<>{}$]{1,80}:([^\s:/@\"'<>{}$]{3,120})@"
                           rb"([A-Za-z0-9.-]{1,120})")
_PLACEHOLDER = re.compile(
    rb"(?i)your|example|change.?me|placeholder|replace|dummy|sample|xxx|\*\*\*|\.\.\.|<|\$\{|\{\{|%\(|%s"
    rb"|environ|getenv|process\.env|^test|^fake|password$|^secret$|^\s|\s\S+\s")

_BLOCKED = tuple((reason, re.compile(pattern)) for reason, pattern in _BLOCKED_CONTENT)
_WARNED = tuple((reason, re.compile(pattern)) for reason, pattern in _WARNED_CONTENT)


def check_name(path: str) -> Finding | None:
    name = PurePosixPath(path).name.lower()
    if name == ".env" or name.startswith(".env.") or (name.endswith(".env") and len(name) > 4):
        if not name.endswith(SAFE_ENV_ENDINGS):
            return Finding(Level.BLOCK, "Environment file, which usually holds secrets")
    if name in ("debug.keystore", ".env.example"):
        return None
    for level, table in ((Level.BLOCK, BLOCKED_NAMES), (Level.WARN, WARNED_NAMES)):
        for reason, patterns in table.items():
            if any(fnmatchcase(name, pattern) for pattern in patterns):
                return Finding(level, reason)
    return None


def check_size(size: int) -> Finding | None:
    if size > MAX_FILE:
        return Finding(Level.BLOCK, "Larger than 100 MB, which GitHub refuses")
    if size > LARGE_FILE:
        return Finding(Level.WARN, "Large file, over 50 MB")
    if size > SCAN_LIMIT:
        return Finding(Level.WARN, "Over 20 MB, so its content was not checked for secrets")
    return None


def check_content(data: bytes) -> Finding | None:
    """Return the most serious finding in a file's content."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # UTF-16, common for files saved by Windows tools
        data = data.decode("utf-16", "replace").encode("utf-8", "replace")

    def at(position: int) -> str:
        number = data.count(b"\n", 0, position) + 1
        return f"line {number}"

    for reason, pattern in _BLOCKED:
        if match := pattern.search(data):
            return Finding(Level.BLOCK, f"{reason}, {at(match.start())}")
    if b"\0" in data[:8192]:
        return None  # The remaining patterns only make sense in text
    for reason, pattern in _WARNED:
        if match := pattern.search(data):
            return Finding(Level.WARN, f"{reason}, {at(match.start())}")
    for match in _URL_PASSWORD.finditer(data):
        if match[2] not in (b"localhost", b"127.0.0.1") and not _PLACEHOLDER.search(match[1]):
            return Finding(Level.WARN, f"Possible password in an address, {at(match.start())}")
    for pattern in (_ASSIGNED, _ENV_ASSIGNED):
        for match in pattern.finditer(data):
            if not _PLACEHOLDER.search(match[1]):
                return Finding(Level.WARN, f"Possible password or key, {at(match.start())}")
    return None


def worst(*findings: Finding | None) -> Finding | None:
    return max((f for f in findings if f), key=lambda f: f.level, default=None)


def check(path: str, size: int, read) -> Finding | None:
    """Check one file. ``read`` returns its bytes and is only called when needed."""
    finding = worst(check_name(path), check_size(size))
    if size > SCAN_LIMIT or (finding and finding.level is Level.BLOCK):
        return finding
    return worst(check_content(read()), finding)
