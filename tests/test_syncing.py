"""Synchronization against a pretend GitHub, with a second clone playing the other computer."""

import os
import subprocess
import time

import pytest
from fake_github import TOKEN

from repobridge import git_ops, scheduling, syncing
from repobridge.errors import Cancelled
from repobridge.github import Account, GitHubClient
from repobridge.models import Status, SyncRule
from repobridge.publishing import PublishError
from repobridge.syncing import ConflictsFound, Resolution

ACCOUNT = Account("me", TOKEN, 42)
SECRET = "gh" + "p_" + "aB3" * 12
SLUG = "me/demo"


@pytest.fixture
def sync(work, inventory, github, git, tmp_path):
    """A published project, and another clone that changes the same repository."""
    work.write(".gitignore", "node_modules/\n.venv/\n*.log\n")
    work.publish()
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(github.path(SLUG)), str(other)], check=True)
    client = GitHubClient(TOKEN, github.base)
    options = {"url_for": github.url, "protocol": "http"}

    class Sync:
        def local(self, files, commit=False):
            for name, text in files.items():
                work.write(name, text)
            if commit:
                work.commit_all("local")

        def remote(self, files, message="from elsewhere"):
            git(other, "pull", "-q")
            for name, text in files.items():
                path = other / name
                if text is None:
                    path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text, encoding="utf-8", newline="\n")
            git(other, "add", "-A")
            git(other, "commit", "-qm", message)
            git(other, "push", "-q")

        def plan(self):
            return syncing.prepare_sync(work.db.project(work.project.key), ACCOUNT, client, **options)

        def run(self, plan=None, selected=None, **extra):
            plan = plan or self.plan()
            chosen = {f.path for f in plan.prepared.files} if selected is None else selected
            return inventory.synchronize(plan, chosen, "Sync", ACCOUNT, client=client, **options, **extra)

        def approve(self, mode="automatic", minutes=60):
            inventory.refresh(work.project.key)
            inventory.set_sync_mode(work.db.project(work.project.key), mode, minutes, True)

        def unattended(self):
            return inventory.synchronize_unattended(work.project.key, ACCOUNT, lambda *_: None, lambda: False,
                                                    client=client, **options)

        def on_github(self, name):
            return github.git(SLUG, "show", f"main:{name}")

        def read(self, name):
            return (work.root / name).read_text("utf-8")

        def assert_clean(self):
            assert git_ops.inspect(str(work.root)).conflicts == 0
            assert not (work.root / ".git/MERGE_HEAD").exists()

    return Sync()


# --- Directions ---------------------------------------------------------------------------

def test_nothing_to_do(sync, work):
    assert sync.plan().nothing_to_do
    result = sync.run()
    assert (result.pulled, result.pushed) == (0, 0) and result.describe() == "Already up to date"


def test_upload_changes(sync, work):
    sync.local({"app.py": "print('new')\n", "extra.py": "x\n", "debug.log": "noise"})
    plan = sync.plan()
    assert {f.path for f in plan.prepared.files} == {"app.py", "extra.py"}
    assert sync.run(plan).pushed == 1
    assert sync.on_github("app.py") == "print('new')" and work.status() is Status.UP_TO_DATE


def test_receive_changes(sync, work):
    sync.remote({"new.py": "n\n", "app.py": None})
    plan = sync.plan()
    assert plan.behind == 1 and set(plan.incoming) == {("New", "new.py"), ("Deleted", "app.py")}
    assert plan.incoming_commits[0].subject == "from elsewhere"
    assert not (work.root / "new.py").exists()  # A plan changes nothing
    assert sync.run(plan).describe() == "1 commit received"
    assert sync.read("new.py") == "n\n" and not (work.root / "app.py").exists()


def test_merge_both_sides(sync, work, github):
    sync.remote({"theirs.py": "t\n"})
    sync.local({"mine.py": "m\n"})
    result = sync.run()
    assert result.pulled == 1 and result.pushed == 2
    assert {"theirs.py", "mine.py"} <= github.files(SLUG)
    assert (work.root / "theirs.py").exists() and work.status() is Status.UP_TO_DATE


def test_unselected_file_stays_pending(sync, work, github):
    sync.local({"a.py": "a\n", "b.py": "b\n"})
    sync.run(selected={"a.py"})
    assert "b.py" not in github.files(SLUG)
    assert [f.path for f in sync.plan().prepared.files] == ["b.py"]


def test_branch_missing_on_github(sync, work, github):
    work.git("checkout", "-qb", "feature")
    sync.local({"f.py": "f\n"})
    plan = sync.plan()
    assert plan.remote_sha == "" and not plan.nothing_to_do
    sync.run(plan)
    assert "f.py" in github.files(SLUG, "feature")


# --- Never lose work ----------------------------------------------------------------------

def test_conflict_changes_nothing_until_decided(sync, work):
    sync.remote({"app.py": "theirs\n"})
    sync.local({"app.py": "mine\n"})
    assert sync.plan().changed_on_both_sides == ["app.py"]
    with pytest.raises(ConflictsFound) as caught:
        sync.run()
    conflict, = caught.value.conflicts
    assert conflict.text == ("<<<<<<< your version\nmine\n=======\ntheirs\n>>>>>>> version from GitHub\n")
    assert sync.read("app.py") == "mine\n" and sync.on_github("app.py") == "theirs"
    sync.assert_clean()
    assert work.status() is Status.SYNC_FAILED
    decided_on = (caught.value.head, caught.value.remote_sha)
    with pytest.raises(PublishError, match="markers"):
        sync.run(resolutions={"app.py": Resolution("text", conflict.text)}, decided_on=decided_on)
    sync.run(resolutions={"app.py": Resolution("text", "both\n")}, decided_on=decided_on)
    assert sync.read("app.py") == "both\n" and sync.on_github("app.py") == "both"
    assert work.status() is Status.UP_TO_DATE
    assert [r.outcome for r in work.db.sync_runs()] == ["synced", "failed", "conflict"]


@pytest.mark.parametrize("choice, expected", [("mine", "mine"), ("theirs", "theirs")])
def test_choose_one_side(sync, choice, expected):
    sync.remote({"app.py": "theirs\n", "other.py": "o\n"})
    sync.local({"app.py": "mine\n"})
    with pytest.raises(ConflictsFound) as caught:
        sync.run()
    sync.run(resolutions={"app.py": Resolution(choice)}, decided_on=(caught.value.head, caught.value.remote_sha))
    assert sync.read("app.py").strip() == sync.on_github("app.py") == expected
    assert sync.on_github("other.py") == "o"


@pytest.mark.parametrize("choice, exists", [("mine", False), ("theirs", True)])
def test_deleted_here_changed_there(sync, work, github, choice, exists):
    sync.remote({"app.py": "theirs\n"})
    (work.root / "app.py").unlink()
    with pytest.raises(ConflictsFound) as caught:
        sync.run()
    assert "deleted this file" in caught.value.conflicts[0].explanation
    sync.run(resolutions={"app.py": Resolution(choice)}, decided_on=(caught.value.head, caught.value.remote_sha))
    assert (work.root / "app.py").exists() is exists is ("app.py" in github.files(SLUG))


def test_binary_conflict_is_not_editable(sync, work):
    sync.remote({"data.bin": "a\0b"})
    sync.local({"data.bin": "c\0d"})
    with pytest.raises(ConflictsFound) as caught:
        sync.run()
    assert caught.value.conflicts[0].text is None


def test_decisions_expire_when_github_moves_on(sync):
    sync.remote({"app.py": "theirs\n"})
    sync.local({"app.py": "mine\n"})
    with pytest.raises(ConflictsFound) as caught:
        sync.run()
    sync.remote({"app.py": "newer\n"})
    with pytest.raises(ConflictsFound):
        sync.run(resolutions={"app.py": Resolution("mine")},
                 decided_on=(caught.value.head, caught.value.remote_sha))
    assert sync.on_github("app.py") == "newer"


def test_unselected_edit_is_never_overwritten(sync):
    sync.remote({"app.py": "theirs\n"})
    sync.local({"app.py": "precious\n", "x.py": "x\n"})
    with pytest.raises(PublishError, match="did not include.*app.py"):
        sync.run(selected={"x.py"})
    assert sync.read("app.py") == "precious\n" and sync.on_github("app.py") == "theirs"


def test_untracked_file_is_never_overwritten(sync):
    sync.remote({"notes.log2": "theirs\n"})
    sync.local({"notes.log2": "precious\n"})
    with pytest.raises(PublishError, match="did not include"):
        sync.run(selected=set())
    assert sync.read("notes.log2") == "precious\n"


def test_push_race_is_refused_not_forced(sync, github):
    sync.local({"mine.py": "m\n"})
    plan = sync.plan()
    raced = []

    def race():
        if not raced and any(p.endswith("git-receive-pack") for _, p in github.requests[-1:]):
            raced.append(1)
            sync.remote({"race.py": "r\n"})

    github.on_push = race
    with pytest.raises(PublishError):
        sync.run(plan)
    assert raced and sync.on_github("race.py") == "r"
    github.on_push = None
    sync.run()
    assert {"race.py", "mine.py"} <= github.files(SLUG)


def test_rewritten_history_on_github_is_not_overwritten(sync, github, git, tmp_path):
    """After a force-push elsewhere the two sides are merged; neither is thrown away."""
    old = github.git(SLUG, "rev-parse", "main")
    other = tmp_path / "other"
    git(other, "commit", "-q", "--amend", "-m", "rewritten")
    git(other, "push", "-qf")
    new = github.git(SLUG, "rev-parse", "main")
    assert new != old
    try:
        sync.run()
    except PublishError:
        assert github.git(SLUG, "rev-parse", "main") == new
    else:
        github.git(SLUG, "merge-base", "--is-ancestor", new, "main")


def test_change_after_review(sync):
    sync.local({"app.py": "reviewed\n"})
    plan = sync.plan()
    sync.local({"app.py": "not reviewed yet\n"})
    with pytest.raises(PublishError, match="changed since your review"):
        sync.run(plan)
    assert sync.on_github("app.py") == "print('hi')"


def test_cancel(sync, work):
    sync.local({"app.py": "x\n"})
    with pytest.raises(Cancelled):
        sync.run(cancelled=lambda: True)
    assert work.status() is Status.CHANGES_PENDING and work.db.sync_runs()[0].outcome == "cancelled"


# --- Secrets ------------------------------------------------------------------------------

def test_secret_in_local_commit_blocks(sync):
    sync.local({"config.py": f"token = '{SECRET}'\n"}, commit=True)
    assert "must not be published" in sync.plan().prepared.problems[0]


def test_secret_already_on_github_does_not_block(sync):
    sync.remote({"old.py": f"token = '{SECRET}'\n"})
    sync.local({"app.py": "x\n"})
    assert sync.run().pushed


def test_repository_became_public(sync, github):
    sync.local({"app.py": "x\n"})
    plan = sync.plan()
    github.repos[SLUG]["private"] = False
    with pytest.raises(PublishError, match="now public"):
        sync.run(plan)


# --- Unattended ---------------------------------------------------------------------------

def test_automatic_only_for_approved_projects(sync, inventory, work):
    sync.local({"app.py": "x\n"})
    assert sync.unattended() is None and inventory.due_projects(time.time() + 9999) == []
    assert sync.on_github("app.py") == "print('hi')"
    sync.approve()
    assert inventory.due_projects(time.time() + 9999) == [work.project.key]
    result = sync.unattended()
    assert result.pushed == 1 and sync.on_github("app.py") == "x"
    assert work.git("log", "-1", "--format=%s") == "Update app.py"
    assert inventory.db.sync_runs()[0].trigger == "automatic"


@pytest.mark.parametrize("prepare, reason", [
    (lambda s, w, g: s.local({"k.py": f"t = '{SECRET}'\n"}), "k.py"),
    (lambda s, w, g: g.repos[SLUG].update(private=False), "now public"),
    (lambda s, w, g: w.git("checkout", "-qb", "side"), "branch side"),
])
def test_unattended_stops_for_a_person(sync, work, github, prepare, reason):
    sync.approve()
    before = github.git(SLUG, "rev-parse", "main")
    prepare(sync, work, github)
    assert sync.unattended() is None and sync.unattended() is None
    runs = [r for r in work.db.sync_runs() if r.trigger == "automatic"]
    assert len(runs) == 1  # The same problem is recorded once
    assert runs[0].outcome == "review" and reason in runs[0].message
    assert github.git(SLUG, "rev-parse", "main") == before and work.status() is Status.SYNC_FAILED


def test_unattended_mass_deletion_stops(sync, work, github):
    sync.local({f"m{i}.py": f"{i}\n" for i in range(20)})
    sync.run()
    sync.approve()
    for i in range(20):
        (work.root / f"m{i}.py").unlink()
    assert sync.unattended() is None
    assert "were deleted" in work.db.sync_runs()[0].message and "m1.py" in github.files(SLUG)


def test_unattended_conflict_waits(sync, work):
    sync.approve("scheduled")
    sync.remote({"app.py": "theirs\n"})
    sync.local({"app.py": "mine\n"})
    assert sync.unattended() is None
    assert work.db.sync_runs()[0].outcome == "conflict" and sync.read("app.py") == "mine\n"
    sync.assert_clean()


def test_quiet_run_leaves_no_history(sync, work):
    sync.approve()
    assert sync.unattended().describe() == "Already up to date" and work.db.sync_runs() == []


def test_failure_is_shown_and_cleared(sync, work, github):
    sync.approve()
    sync.local({"app.py": "x\n"})
    github.refuse_push = True
    assert sync.unattended() is None and work.status() is Status.SYNC_FAILED
    assert TOKEN not in work.db.sync_runs()[0].message
    github.refuse_push = False
    sync.unattended()
    assert work.status() is Status.UP_TO_DATE


def test_due():
    now = 1_000_000.0
    rule = SyncRule("k", "scheduled", 60, last_run=now - 3599)
    assert not scheduling.is_due(rule, now) and scheduling.is_due(rule, now + 1)
    rule = SyncRule("k", "automatic", last_run=now - 60)
    assert not scheduling.is_due(rule, now, now - 10)  # Still being edited
    assert scheduling.is_due(rule, now, now - 300)
    assert not scheduling.is_due(rule, now) and scheduling.is_due(rule, now + 900)
    rule.failing = True
    assert not scheduling.is_due(rule, now, now - 300) and scheduling.is_due(rule, now + 1800)
    assert scheduling.is_due(SyncRule("k", "scheduled", 60, last_run=now + 50), now)
    assert not scheduling.is_due(SyncRule("k", "manual"), now)


# --- History ------------------------------------------------------------------------------

def test_commit_history(sync, work):
    sync.local({"a.py": "a\n"}, commit=True)
    commits = syncing.history(str(work.root))
    assert [c.subject for c in commits] == ["local", "First version"]
    assert [c.on_github for c in commits] == [False, True]


def test_rules_and_runs_survive_restart(sync, work, inventory):
    from repobridge.database import Database
    sync.approve("scheduled", 30)
    sync.run()
    with Database(inventory.db.path) as again:
        rule = again.sync_rules()[work.project.key]
        assert (rule.mode, rule.interval_minutes, rule.repository, rule.private) == ("scheduled", 30, SLUG, True)
        assert again.sync_runs()[0].outcome == "current"


def test_check_for_changes(sync, work, inventory, github):
    sync.remote({"n.py": "n\n"})
    problems = inventory.check_for_changes([work.project.key], ACCOUNT, lambda *_: None, lambda: False,
                                           client=GitHubClient(TOKEN, github.base), url_for=github.url,
                                           protocol="http")
    assert problems == [] and work.status() is Status.CHANGES_PENDING and not os.path.exists(work.root / "n.py")
