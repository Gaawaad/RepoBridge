"""The assistant against a pretend service. Nothing here can reach a real one."""

import json
import sys
import time
from dataclasses import replace

import pytest
from fake_ai import KEY, FakeAI
from fake_github import TOKEN

from repobridge.ai import apply, keys, providers, tasks
from repobridge.ai.providers import PROVIDERS, AIError, Connection
from repobridge.ai.tasks import TASKS
from repobridge.errors import AppError, Cancelled
from repobridge.github import GitHubClient

SECRET = "gh" + "p_" + "aB3" * 12
EXCLUDES = frozenset({"node_modules"})


@pytest.fixture
def ai():
    fake = FakeAI()
    yield fake
    fake.close()


@pytest.fixture
def groq(ai):
    return Connection(replace(PROVIDERS["groq"], base=ai.base), "openai/gpt-oss-120b", KEY)


@pytest.fixture
def ollama(ai):
    return Connection(PROVIDERS["ollama"], "gemma3", "", ai.base)


@pytest.fixture
def project(tree, inventory):
    root = tree({"p/requirements.txt": "flask\n", "p/app.py": "SOURCE_CODE = 1\n", "p/.env": "A=1\n",
                 "p/config.py": f"token = '{SECRET}'\n", "p/node_modules/x/package.json": "{}"}) / "p"
    return inventory.register(str(root))


# --- Providers ----------------------------------------------------------------------------

def test_models_and_answer(ai, groq):
    names = providers.models(groq)
    assert names == ["openai/gpt-oss-120b", "other-chat"]  # Speech and embedding models are not for this
    assert providers.preferred(groq, names) == "openai/gpt-oss-120b"
    assert providers.preferred(replace(groq, model="gone"), ["x"]) == ""
    assert providers.ask(groq, "S", "U") == "An answer"
    path, body = ai.requests[-1]
    assert path == "/chat/completions" and [m["content"] for m in body["messages"]] == ["S", "U"]


def test_ollama(ai, ollama):
    assert "whisper-large-v3" in providers.models(ollama)
    ai.answer = "<think>\nhm\n</think>\n\nHello"
    assert providers.ask(ollama, "S", "U") == "Hello"
    assert ai.requests[-1][1]["options"]["num_ctx"] >= 8192
    ai.models = []
    with pytest.raises(AIError, match="ollama pull"):
        providers.models(ollama)


def test_where_the_text_goes(ollama, groq):
    assert groq.leaves_computer and not ollama.leaves_computer
    assert replace(ollama, model="gpt-oss:120b-cloud").leaves_computer
    assert replace(ollama, address="http://192.168.1.5:11434").leaves_computer
    assert not replace(ollama, address="").leaves_computer


@pytest.mark.parametrize("address, valid", [
    ("http://localhost:11434", True), ("https://ai.example.org/ollama", True), ("localhost:11434", False),
    ("file:///etc/passwd", False), ("http://u:p@host", False), ("http://", False), ("http://h:99999", False)])
def test_address(address, valid):
    assert providers.valid_address(address) is valid


@pytest.mark.parametrize("failure, message", [
    ((401, {"error": {"message": "no"}}), "did not accept the API key"),
    ((400, [{"error": {"message": "API key not valid. Please pass a valid API key."}}]), "did not accept the API key"),
    ((429, {"error": {"message": "slow down"}}), "limit"), ((404, {"detail": "gone"}), "does not offer the model"),
    ((413, {}), "too large"), ((503, "x"), "problem right now"), ((400, {"error": "odd"}), "odd")])
def test_errors_are_explained(ai, groq, failure, message):
    ai.failure = failure
    with pytest.raises(AIError, match=message):
        providers.ask(groq, "S", "U")


def test_key_never_appears_in_errors(ai, groq):
    with pytest.raises(AIError) as caught:
        providers.ask(replace(groq, key="wrong-key-123"), "S", "U")
    assert "wrong-key-123" not in str(caught.value) and "wrong-key-123" not in repr(replace(groq, key="wrong-key-123"))


def test_strange_answers(ai, groq):
    for answer in ("", None, "<think>only</think>"):
        ai.answer = answer
        with pytest.raises(AIError, match="empty"):
            providers.ask(groq, "S", "U")
    ai.answer, ai.finish = "half", "length"
    with pytest.raises(AIError, match="cut off"):
        providers.ask(groq, "S", "U")
    for raw in (b"<html>", b"[]", b'"x"', b"\xff\xfe"):
        ai.raw = raw
        with pytest.raises(AIError, match="properly"):
            providers.ask(groq, "S", "U")
    for raw in (b"{}", b'{"choices": []}', b'{"choices": [5]}', b'{"choices": [{"message": "x"}]}'):
        ai.raw = raw
        with pytest.raises(AIError, match="empty"):
            providers.ask(groq, "S", "U")


def test_redirect_does_not_carry_the_key(ai, groq):
    other = FakeAI()
    ai.redirect = other.base + "/chat/completions"
    with pytest.raises(AIError):
        providers.ask(groq, "S", "U")
    assert other.requests == []
    other.close()


def test_cancel_does_not_wait(ai, groq):
    ai.delay = 5
    started = time.monotonic()
    with pytest.raises(Cancelled):
        providers.ask(groq, "S", "U", lambda: time.monotonic() - started > 0.3)
    assert time.monotonic() - started < 2


def test_unreachable(ollama, groq):
    with pytest.raises(AIError, match="Ollama does not answer"):
        providers.models(replace(ollama, address="http://127.0.0.1:9"))
    with pytest.raises(AIError, match="could not be reached"):
        providers.models(replace(groq, provider=replace(PROVIDERS["groq"], base="http://127.0.0.1:9")))


# --- Keys ---------------------------------------------------------------------------------

def test_keys():
    name = "test-only"
    try:
        keys.store(name, f" {KEY}\n")
        assert keys.load(name) == KEY
        keys.store(name, "second-key")
        assert keys.load(name) == "second-key"
    finally:
        keys.forget(name)
    assert keys.load(name) == "" and keys.PERMANENT is (sys.platform == "win32")
    keys.forget(name)  # Nothing there is fine
    for bad in ("", "two words", "schlüssel"):
        with pytest.raises(AppError):
            keys.store(name, bad)


# --- What is sent -------------------------------------------------------------------------

def test_request_shows_facts_but_no_secrets_or_code(project):
    request = tasks.build(TASKS["readme"], project, EXCLUDES)
    assert "flask" in request.preview and "app.py" in request.preview and "Python" in request.preview
    assert "SOURCE_CODE" not in request.preview and "node_modules" not in request.preview
    assert SECRET not in request.preview


def test_source_excerpts_are_optional_and_checked(project):
    request = tasks.build(TASKS["readme"], project, EXCLUDES, sources=True)
    assert "SOURCE_CODE" in request.preview and SECRET not in request.preview
    assert request.withheld == ["config.py"]
    assert "SOURCE_CODE" not in tasks.build(TASKS["name"], project, EXCLUDES, sources=True).preview


def test_links_are_not_followed(project, tmp_path):
    from pathlib import Path
    (tmp_path / "private.md").write_text("PRIVATE")
    try:
        Path(project.path, "README.md").symlink_to(tmp_path / "private.md")
    except OSError:
        pytest.skip("No permission to create links")
    assert "PRIVATE" not in tasks.build(TASKS["readme"], project, EXCLUDES).preview


@pytest.fixture
def repo(project, git):
    from pathlib import Path
    root = Path(project.path)
    git(root, "init", "-q")
    git(root, "add", "app.py", "requirements.txt")
    git(root, "commit", "-qm", "Start here")
    return root


def test_changes(repo, project):
    (repo / ".gitignore").write_text(".env\n")
    (repo / "app.py").write_text("SOURCE_CODE = 2\n")
    text = tasks.build(TASKS["commit"], project, EXCLUDES)
    assert "-SOURCE_CODE = 1" in text.preview and "+SOURCE_CODE = 2" in text.preview
    assert text.withheld == ["config.py"] and SECRET not in text.preview and "A=1" not in text.preview
    only = tasks.build(TASKS["commit"], project, EXCLUDES, selected={".gitignore"})
    assert "SOURCE_CODE" not in only.preview and "New file .gitignore" in only.preview and only.withheld == []


def test_removed_secret_is_not_sent(repo, project, git):
    (repo / "app.py").write_text(f"a = 1\nkey = '{SECRET}'\n")
    git(repo, "commit", "-qam", "oops")
    (repo / "app.py").write_text("a = 1\n")
    request = tasks.build(TASKS["commit"], project, EXCLUDES, selected={"app.py"})
    assert SECRET not in request.preview and request.withheld == ["app.py"]


def test_summary_of_the_last_commit(repo, project, git):
    (repo / ".gitignore").write_text(".env\nconfig.py\nnode_modules/\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "Ignore things")
    text = tasks.build(TASKS["summary"], project, EXCLUDES).preview
    assert "Ignore things" in text and "+config.py" in text
    with pytest.raises(AppError, match="no changes"):
        tasks.build(TASKS["commit"], project, EXCLUDES, selected=set())


def test_changes_need_git(project):
    with pytest.raises(AppError, match="no Git repository"):
        tasks.build(TASKS["commit"], project, EXCLUDES)


def test_large_changes_are_limited(repo, project):
    for number in range(40):
        (repo / f"big{number}.txt").write_text("word word word\n" * 2000)
    assert len(tasks.build(TASKS["commit"], project, EXCLUDES).preview) < 60_000


# --- Answers ------------------------------------------------------------------------------

@pytest.mark.parametrize("task, answer, expected", [
    ("readme", "```markdown\n# Shop\n\n```sh\nrun\n```\n```", "# Shop\n\n```sh\nrun\n```\n"),
    ("readme", "```markdown\n# Shop\n```", "# Shop\n"), ("readme", "# A\r\nb", "# A\nb\n"),
    ("commit", "```\nCommit message: Add tax\n\n- one\n```", "Add tax\n\n- one"), ("commit", '"Add tax"', "Add tax"),
    ("topics", "- Machine Learning\n2. #flask\n`C++`\n- flask, web_api\n" + "x" * 60,
     "machine-learning\nflask\nc\nweb-api"),
    ("name", "1. shop-api\n2. orders\n2. orders", "shop-api\norders"),
    ("gitignore", "```\n# Logs\n*.log\n*\n/\n**/*\n!.env\nHere are some rules\n# End\n```", "# Logs\n*.log")])
def test_cleaning(task, answer, expected):
    assert TASKS[task].clean(answer) == expected


def test_answer_is_kept_as_draft(inventory, project, ai, groq):
    ai.answer = "# Shop"
    request = inventory.build_request(project, TASKS["readme"])
    assert ai.requests == [] and inventory.db.drafts() == []  # Collecting sends nothing
    draft = inventory.ask_ai(project, request, groq)
    assert draft.text == "# Shop\n" and inventory.db.drafts()[0].model == "Groq, openai/gpt-oss-120b"
    assert json.loads(json.dumps(ai.requests[0][1]))["messages"][1]["content"] == request.user  # As shown
    ai.answer = "*\n!x"
    with pytest.raises(AIError, match="nothing usable"):
        inventory.ask_ai(project, inventory.build_request(project, TASKS["gitignore"]), groq)


# --- Applying -----------------------------------------------------------------------------

def draft_of(inventory, project, task="readme", text="new\n"):
    from repobridge.models import Draft
    draft = Draft(project.key, project.name, task, "m", text)
    draft.id = inventory.db.add_draft(draft)
    return draft


def test_save_keeps_the_old_version(inventory, project):
    from pathlib import Path
    target = Path(project.path, "README.md")
    draft = draft_of(inventory, project)
    inventory.save_suggestion(project, draft, "README.md", "one\n", None)
    target.write_bytes(b"mine\r\n")
    with pytest.raises(AppError, match="changed in the meantime"):
        inventory.save_suggestion(project, draft, "README.md", "two\n", b"one\n")
    assert target.read_bytes() == b"mine\r\n"
    said = inventory.save_suggestion(project, draft, "README.md", "two\n", b"mine\r\n")
    assert target.read_bytes() == b"two\r\n"  # Same line endings as before
    kept = list((Path(inventory.db.path).parent / "backups").iterdir())
    assert [k.read_bytes() for k in kept] == [b"mine\r\n"] and str(kept[0]) in said
    assert inventory.db.drafts()[0].outcome == "Saved as README.md"
    assert not [n for n in Path(project.path).iterdir() if n.name.endswith(".repobridge")]


@pytest.mark.parametrize("name", ["../x.md", "/etc/x", "C:\\x.md", ".git/config", "a/.GIT/hooks/x", "", "docs/",
                                  "README.md:stream", ".git./config"])
def test_never_outside_the_project(project, name):
    with pytest.raises(AppError):
        apply.write(project, name, "x", None, None)


def test_append_rules():
    text = apply.append_rules(b"*.log\r\nbuild/", "# Python\n*.log\n__pycache__/")
    assert text == "*.log\nbuild/\n\n# Python\n__pycache__/\n"
    with pytest.raises(AppError, match="all of these"):
        apply.append_rules(b"*.log\n", "# Logs\n*.log")


def test_topics_are_added_not_replaced(inventory, project, github):
    github.add("me/p", topics=["flask"])
    project.git.github_slug = "me/p"
    client = GitHubClient(TOKEN, github.base)
    draft = draft_of(inventory, project, "topics")
    inventory.save_topics(project, draft, ["flask", "shop"], client)
    assert github.repos["me/p"]["topics"] == ["flask", "shop"]
    with pytest.raises(AppError, match="allows 20"):
        inventory.save_topics(project, draft, [f"t{i}" for i in range(19)], client)


def test_off_by_default(inventory):
    assert inventory.ai_connection() is None


def test_only_the_newest_drafts_are_kept(inventory, project):
    for number in range(105):
        draft_of(inventory, project, text=str(number))
    drafts = inventory.db.drafts()
    assert len(drafts) == 100 and drafts[0].text == "104"
    inventory.db.delete_drafts()
    assert inventory.db.drafts() == []
