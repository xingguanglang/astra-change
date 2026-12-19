"""Exercise the differential test gate on an offline, scripted checkout example."""
from contextlib import contextmanager
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astra import team
from astra.team_verify import verify
from tools.fixtures.team_semantic.fixture import materialize


COMMAND = [sys.executable, "-B", "-S", "-m", "unittest", "-q", "test_checkout"]
SESSION = "checkout"
AGENTS = team.AGENTS


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def head(repo, branch="HEAD"):
    return team.git(repo, "rev-parse", "--verify", branch).decode().strip()


def change(root, scenario):
    files = materialize(root, scenario)
    team.git(root, "add", "--", *files)
    team.git(root, "commit", "--quiet", "-m", scenario)


@contextmanager
def example():
    with TemporaryDirectory(prefix="astra-semantic-") as folder:
        base = Path(folder).resolve()
        repo, directory = base / "repo", base / "workers"
        repo.mkdir()
        team.git(repo, "init", "--quiet", "--template=", "-b", "main")
        team.git(repo, "config", "core.autocrlf", "false")
        change(repo, "base")
        state = team.start(repo, SESSION, agents=AGENTS, directory=directory)
        for name in AGENTS:
            change(directory / name, name)
        yield repo, directory, state


def run():
    with example() as (repo, directory, state):
        require(not team.status(repo, SESSION)["overlaps"], "Independent changes expected")
        preview = team.sync(repo, SESSION, require_changes=AGENTS)
        require(preview["status"] == "ready", "Git should merge the three files")
        before = verify(repo, SESSION, preview["commit"], COMMAND, require_changes=AGENTS, pairs=True)
        require(before["status"] == "possible_interaction", "Missed interaction")
        require(before["failing_pairs"] == [["claude", "codex"]], "Wrong pair")
        require(head(repo, state["integration"]) == state["base"], "Verification moved the branch")
        change(directory / "claude", "repair")
        revised = team.sync(repo, SESSION, require_changes=AGENTS)
        require(revised["status"] == "ready", "Missing revised preview")
        after = verify(repo, SESSION, revised["commit"], COMMAND, require_changes=AGENTS, pairs=True)
        require(after["status"] == "passed", "Repaired branch failed")
        require(head(repo, state["integration"]) == state["base"], "Unexpected publication")
        merged = team.sync(repo, SESSION, publish=True, expect=after["commit"], require_changes=AGENTS)
        require(merged["status"] == "merged" and head(repo, state["integration"]) == after["commit"],
                "Published commit differs from the checked revision")
        require(head(repo) == state["base"], "Original branch moved")
        return dict(mode="scripted", overlaps=[], before=before, after=after,
                    applied=merged["commit"], original_unchanged=True)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
