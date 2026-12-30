"""Sample secrets are assembled at run time, so this file contains none."""

import pytest

from repobridge import safety
from repobridge.safety import Level, check, check_name


@pytest.mark.parametrize("name, level", [
    (".env", Level.BLOCK), ("app/.env.production", Level.BLOCK), ("prod.env", Level.BLOCK),
    ("ssh/id_rsa", Level.BLOCK), ("cert.PFX", Level.BLOCK), ("infra/terraform.tfstate", Level.BLOCK),
    ("app/release.keystore", Level.BLOCK),
    ("credentials.json", Level.WARN), ("arduino_secrets.h", Level.WARN), ("server.pem", Level.WARN),
    ("users.sqlite3", Level.WARN),
    (".env.example", None), ("id_rsa.pub", None), ("android/app/debug.keystore", None), ("main.py", None),
    ("environment.yml", None), ("monkey.py", None), ("environment.ts", None),
])
def test_names(name, level):
    finding = check_name(name)
    assert (finding.level if finding else None) == level


PEM = "-----BEGIN {}PRIVATE KEY-----"
BLOCKED = {
    "rsa key": PEM.format("RSA ") + "\n" + "MIIEpAIBAAKCAQEA7" * 3,
    "plain key": PEM.format("") + "\r\n" + "MIIEvQIBADANBgkqh" * 3,
    "key in json": '{"private_key": "' + PEM.format("") + "\\n" + "MIIEvQIBADANBgkqh" * 3 + '"}',
    "github": "t = '" + "gh" + "p_" + "aB3" * 12 + "'",
    "aws": "id=" + "AK" + "IA" + "QWERTYUIOPASDFGH",
    "anthropic": "sk-" + "ant-" + "api03-" + "x1Y2" * 12,
    "groq": "gs" + "k_" + "a1B2" * 13,
    "nvidia": "nv" + "api-" + "a1B2" * 16,
    "telegram": "12345678" + "90:" + "AA" + "b" * 33,
}
WARNED = {
    "python": 'DB_PASSWORD = "hunter2hunter2"',
    "json": '{"api_key": "a81jf02kd92"}',
    "c++": 'const char* password = "MyHomeWifi1";',
    "c++ array": 'char wifi_pass[] = "MyHomeWifi1";',
    "arduino": 'WiFi.begin("Home", "MyHomeWifi1");',
    "env": "export STRIPE_SECRET=abc123def456",
    "url": "postgres://admin:s3cretpw@db.internal/app",
    "google": "AI" + "za" + "b" * 35,
    "utf-16": 'password = "hunter2hunter2"',
}
CLEAN = [
    'password = os.environ["DB_PASSWORD"]', 'api_key = "YOUR_API_KEY"', 'password = "changeme"',
    'API_KEY=${API_KEY}', 'postgres://user:password@localhost/app', 'secret = ""',
    'label.password = "Enter the password again"', "if '-----BEGIN PRIVATE KEY-----' in text: pass",
    "token = get_token()", "const apiKey = process.env.API_KEY",
]


@pytest.mark.parametrize("name", BLOCKED)
def test_certain_secrets_are_blocked(name):
    finding = check("notes.txt", 100, lambda: b"first\n" + BLOCKED[name].encode())
    assert finding.level is Level.BLOCK and "line 2" in finding.reason


@pytest.mark.parametrize("name", WARNED)
def test_possible_secrets_are_flagged_without_repeating_them(name):
    finding = check("notes.txt", 100, lambda: WARNED[name].encode("utf-16" if name == "utf-16" else "utf-8"))
    assert finding.level is Level.WARN
    assert "hunter2" not in finding.reason and "MyHome" not in finding.reason


@pytest.mark.parametrize("text", CLEAN)
def test_placeholders_are_not_flagged(text):
    assert check("notes.txt", 100, text.encode) is None


def test_sizes():
    assert check("a.bin", safety.MAX_FILE + 1, lambda: b"").level is Level.BLOCK
    assert check("a.bin", safety.MAX_FILE, lambda: b"").level is Level.WARN
    assert "not checked" in check("a.bin", safety.SCAN_LIMIT + 1, lambda: b"").reason
    assert check("a.bin", 10, lambda: b"\0\1") is None


def test_hostile_content_is_checked_quickly():
    import time
    start = time.monotonic()
    for text in (b"password" * 200_000, b"a://" * 300_000, b"eyJ" + b"a" * 1_000_000, b"A" * 2_000_000,
                 b" " * 2_000_000, b"-----BEGIN " * 100_000):
        check("x.txt", len(text), lambda text=text: text)
    assert time.monotonic() - start < 20


def test_this_repository_contains_no_blocked_content():
    from pathlib import Path
    root = Path(__file__).parent.parent
    for path in [*root.glob("src/**/*.py"), *root.glob("tests/*.py")]:
        finding = check(path.name, path.stat().st_size, path.read_bytes)
        assert finding is None or finding.level < Level.BLOCK, (path, finding)
