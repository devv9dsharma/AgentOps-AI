"""Verify two clean local checkouts and retain command logs and sampled resource usage."""
import argparse
import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (
    ".gitignore", "Makefile", "requirements.lock", "README.md", "DESIGN_DECISIONS.md",
    "THIRD_PARTY_NOTICES.md", "agentops", "data", "docs", "scripts", "tests",
)
SAMPLE_SECONDS = 0.05
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def git(checkout: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", f"core.hooksPath={os.devnull}", *args], cwd=checkout, env=GIT_ENV, text=True
    ).strip()


def create_source(path: Path) -> None:
    path.mkdir()
    for name in SOURCE:
        original = ROOT / name
        if original.is_dir():
            shutil.copytree(original, path / name, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store", "interview.md", "resume.md"))
        else:
            shutil.copy2(original, path / name)
    git(path, "init", "--quiet", "--template=")
    git(path, "add", "--all")
    git(path, "-c", "user.name=AgentOps Acceptance", "-c", "user.email=acceptance@example.invalid",
        "commit", "--quiet", "-m", "Acceptance snapshot")


def tree_rss(pid: int) -> int:
    rows = subprocess.check_output(["ps", "-axo", "pid=,ppid=,rss="], text=True)
    processes = [tuple(map(int, row.split())) for row in rows.splitlines()]
    tree = {pid}
    while True:
        descendants = {child for child, parent, _ in processes if parent in tree}
        if descendants.issubset(tree):
            return 1024 * sum(rss for child, _, rss in processes if child in tree)
        tree.update(descendants)


def run(checkout: Path, logs: Path, name: str, *args: str, measure: bool = False) -> dict:
    logfile = logs / (name + ".log")
    print(f"[{name}] {shlex.join(args)}", flush=True)
    start = time.perf_counter()
    peak = 0
    with logfile.open("wb") as stream, subprocess.Popen(
        args, cwd=checkout, stdout=stream, stderr=subprocess.STDOUT
    ) as process:
        while measure and process.poll() is None:
            peak = max(peak, tree_rss(process.pid))
            try:
                process.wait(timeout=SAMPLE_SECONDS)
            except subprocess.TimeoutExpired:
                continue
        exit_code = process.wait()
    if exit_code:
        print(logfile.read_text()[-3000:])
        raise SystemExit(f"Command exited {exit_code}. See {logfile}")
    result = {"command": list(args), "exit_code": exit_code, "log": logfile.name}
    if measure:
        result["observed_wall_seconds"] = round(time.perf_counter() - start, 4)
        result["sampled_peak_process_tree_rss_bytes"] = peak
    return result


def newest_run(checkout: Path, workspace: str = ".work") -> Path:
    run_dir, = (checkout / workspace / "evaluation").glob("run-*")
    return run_dir


def verify_run(path: Path) -> None:
    manifest = json.loads((path / "manifest.json").read_text())
    summary = manifest["summary"]
    assert summary["failure_ids"] == ["S25", "S26"], summary
    assert summary["numeric_correctness"]["passed"] == summary["numeric_correctness"]["total"] > 0, summary
    for label in ("appropriate_clarification", "appropriate_refused"):
        assert summary[label]["passed"] == summary[label]["total"] > 0, summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--python", default="python3.11")
    parser.add_argument("--wheelhouse", type=Path)
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    work = Path(mkdtemp(prefix="acceptance-", dir=args.workspace.resolve()))
    source = work / "source"
    log_dir = work / "logs"
    log_dir.mkdir()
    create_source(source)
    setups = []
    defaults = []
    validation = []
    for label in ("a", "b"):
        checkout = work / label
        git(work, "clone", "--quiet", "--no-hardlinks", str(source), str(checkout))
        assert not git(checkout, "status", "--porcelain"), "Expected a clean checkout"
        setup = ["make", "setup", f"PYTHON={args.python}"]
        if args.wheelhouse:
            wheels = args.wheelhouse.resolve(strict=True)
            setup.append("PIP_ARGS=--no-index --find-links " + shlex.quote(str(wheels)))
        setups.append(run(checkout, log_dir, f"{label}-setup", *setup))
        if label == "a":
            validation.append(run(checkout, log_dir, "tests", "make", "test"))
            validation.append(run(checkout, log_dir, "smoke", "make", "smoke"))
        defaults.append(run(checkout, log_dir, f"{label}-default", "make", "reproduce", measure=True))
        verify_run(newest_run(checkout))
        assert not git(checkout, "status", "--porcelain"), "A project command dirtied tracked files"

    first, second = (newest_run(work / label) for label in ("a", "b"))
    checkout = work / "a"
    validation.append(run(checkout, log_dir, "compare", ".venv/bin/python", "-m", "agentops",
                          "compare-runs", str(first), str(second)))
    validation.append(run(checkout, log_dir, "demo", "make", "demo"))
    demo_log = (log_dir / "demo.log").read_text()
    examples = json.loads(demo_log.split(" --audit ", 1)[1].split("\n", 1)[1])
    assert [example["answer"]["status"] for example in examples] == ["answered", "clarification"]
    assert [len(example["trace"]) for example in examples] == [7, 3]

    larger = run(checkout, log_dir, "large", "make", "reproduce", "ROWS=100000", "WORK=.work/large", measure=True)
    large = newest_run(checkout, ".work/large")
    verify_run(large)
    for observed, path in zip([*defaults, larger], (first, second, large), strict=True):
        observed["run"] = str(path.relative_to(work))
        observed["generated_bytes"] = sum(
            item.stat().st_size
            for root in (path, path.parent.parent / "default")
            for item in root.rglob("*") if item.is_file()
        )
        assert observed["sampled_peak_process_tree_rss_bytes"] < 2_000_000_000
        assert observed["generated_bytes"] < 1_000_000_000

    report = {
        "setups": setups, "commands": validation, "default_runs": defaults, "larger_run": larger,
        "comparison": json.loads((log_dir / "compare.log").read_text()),
        "rss_sample_wait_seconds": SAMPLE_SECONDS,
        "test_summary": (log_dir / "tests.log").read_text().splitlines()[-1],
    }
    (work / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"Acceptance passed. Report at {work / 'report.json'}")


if __name__ == "__main__":
    main()
