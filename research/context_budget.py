"""Compare team_status output on one disposable Git session and 90 projections of its state."""
from copy import deepcopy
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from itertools import combinations
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from astra import team, team_mcp
from astra.team_merge import run_git

BASE = "0dc181e13c32e717c8af4d82db0238a259a2f91f"
ORIGINAL = "a344a5753242f661f9d1b14816d994c0e74b8d616ed6b25892d572d03f7ef306"
FILES = [f"src/Rule{i:02d}.py" for i in range(1, 30)] + ["zzz/PriceRule.py"]
AGENTS = ("codex", "claude", "antigravity")
BUDGETS = (256, 512, 1024, 4000)


def previous(folder):
    blob = team.git(ROOT, "cat-file", "blob", BASE + ":astra/team_mcp.py")
    if sha256(blob).hexdigest() != ORIGINAL:
        raise ValueError("Unrecognized baseline renderer.")
    path = folder / "old.py"
    path.write_bytes(blob)
    spec = spec_from_file_location("old_team_view", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._team_text


def collect(folder):
    repo = folder / "main"
    repo.mkdir()
    team.git(repo, "init", "-q", "--template=", "-b", "main")
    team.git(repo, "config", "core.autocrlf", "false")
    for filename in FILES:
        path = repo / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"price = 10\n")
    team.git(repo, "add", "--", *FILES)
    run_git(repo, "commit", "-qm", "Pricing rules", _timestamp=1767225600)
    directory = folder / "workers"
    team.start(repo, "pricing", agents=AGENTS, directory=directory)
    for name in AGENTS:
        team.note(directory / name, "pricing", "Review pricing", FILES)
    for name, amount in zip(AGENTS[:2], (20, 30), strict=True):
        (directory / name / FILES[-1]).write_bytes(f"price = {amount}\n".encode())
    data = team.status(repo, "pricing")
    if ([r["path"] for r in data["overlaps"]] != FILES or any(
            set(row["dirty"]) != ({FILES[-1]} if name in AGENTS[:2] else set())
            for name, row in data["workers"].items())):
        raise ValueError("Unexpected Git state.")
    return data


def visible(text, filename, writers):
    token = json.dumps(filename)
    lines = text.splitlines()
    row = next((line for line in lines if line.startswith(f"重叠 {token}")), "")
    # Require direct evidence linking each writer to this path. Totals and
    # name lists mixing editors with observers do not satisfy this criterion.
    named = " · 2 人已改 " + " + ".join(sorted(writers)) + " · "
    explicit = named in row or all(f"{name} 未提交 {token}" in lines for name in writers)
    return bool(row), explicit


def thresholds(renderer, data):
    # Brute-force the bounded range. Visibility need not be monotonic in
    # general when individual strings also have budget-dependent truncation.
    first_path = first_pair = None
    stable = 256
    for budget in range(256, 4001):
        text = renderer(data, "pricing", budget)
        seen, pair = visible(text, FILES[-1], AGENTS[:2])
        if seen and first_path is None:
            first_path = budget
        if pair and first_pair is None:
            first_pair = budget
        if not pair:
            stable = budget + 1
    if stable > 4000:
        raise ValueError("Criterion not met within the default budget.")
    return first_path, first_pair, stable


def compare(render, data, codec):
    scenarios = []
    for target in FILES:
        for writers in combinations(AGENTS, 2):
            point = deepcopy(data)
            for name, row in point["workers"].items():
                row["dirty"] = [target] if name in writers else []
            scenarios.append((point, target, writers))
    results = []
    for budget in BUDGETS:
        paths = names = 0
        for point, target, writers in scenarios:
            text = render(point, "pricing", budget)
            if len(text) > budget:
                raise ValueError("Exceeded the requested character budget.")
            seen, attributed = visible(text, target, writers)
            paths += seen
            names += attributed
        results.append(dict(budget=budget, paths_visible=paths, writers_identified=names,
                            projections=len(scenarios)))
    first, direct, stable = thresholds(render, data)
    text = render(data, "pricing", stable)
    full = render(data, "pricing", 4000)
    return dict(real_worktrees=dict(first_path_chars=first, first_attribution_chars=direct,
                                   stable_attribution_chars_through_4000=stable,
                                   stable_response_tokens=len(codec.encode(text)) if codec else None,
                                   default_response_tokens=len(codec.encode(full)) if codec else None),
                projections=results)


def run():
    # Optional local tokenizer only. Never download a vocabulary as part of this experiment.
    def offline(event, args):
        if event in ("socket.getaddrinfo", "socket.connect"):
            raise OSError("Offline experiment")

    sys.addaudithook(offline)
    try:
        import tiktoken
        codec = tiktoken.get_encoding("o200k_base")
    except (ImportError, OSError, ValueError):
        codec = None
    with TemporaryDirectory(prefix="astra-budget-") as directory:
        folder = Path(directory).resolve()
        old = previous(folder)
        data = collect(folder)
        return dict(model_calls=0, token_encoding=codec.name if codec else None, baseline=BASE,
                    description="One Git fixture and 90 projections from the same status. Response text only.",
                    before=compare(old, data, codec), after=compare(team_mcp._team_text, data, codec))


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=True, indent=2))
