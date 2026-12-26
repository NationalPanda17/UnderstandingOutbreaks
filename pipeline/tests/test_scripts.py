"""Tests of the maintenance scripts (backup, issues). Nothing here reaches a network."""
import datetime as dt
import importlib.util
import json
import subprocess
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


B, I = _load("backup_state"), _load("open_issues")


def _state(d: Path, snaps=("s1", "s2")):
    d.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"series_id": ["a", "a"], "period": ["2026-01-05"] * 2, "snapshot_id": ["s1", "s2"], "value": [1.0, 2.0]}).to_parquet(d / "revisions.parquet")
    (d / "snapshots.json").write_text(json.dumps([{"id": s} for s in snaps]))
    for f in ("event_ids.json", "event_history.json", "event_reports.json"):
        (d / f).write_text("{}")
    return d


@pytest.fixture
def bucket(tmp_path, monkeypatch):
    """A folder that answers the few AWS CLI calls the script makes."""
    root = tmp_path / "bucket"
    root.mkdir()
    local = lambda u: root / u.removeprefix("s3://private/") if u.startswith("s3://") else Path(u)  # noqa: E731

    def fake(*a):
        cmd, *rest = [x for x in a if x != "--only-show-errors"]
        rec = "--recursive" in rest
        rest = [local(x) for x in rest if x != "--recursive"]
        if cmd == "ls":
            subs = sorted(p.name for p in rest[0].iterdir()) if rest[0].exists() else []
            if not subs:
                raise subprocess.CalledProcessError(1, "aws", stderr="")
            return "\n".join(f"                           PRE {n}/" for n in subs)
        if cmd == "cp":
            for f in (rest[0].iterdir() if rec else [rest[0]]):
                out = rest[1] / f.name if rec else rest[1]
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(f.read_bytes())
        if cmd == "rm":
            assert "backup" in str(rest[0])
            import shutil
            shutil.rmtree(rest[0])
        return ""
    monkeypatch.setattr(B, "aws", fake)
    monkeypatch.setenv("R2_STATE_BUCKET", "private")
    return root


def test_backups_are_kept_for_eight_weeks_and_twelve_months():
    weeks = [f"2026-W{w:02d}" for w in range(40, 52)]
    make, remove = B.plan({"weekly": weeks, "monthly": ["2026-11", "2026-12"]}, dt.date(2026, 12, 24))
    assert make == ["weekly/2026-W52"] and remove == [f"weekly/2026-W{w}" for w in range(40, 45)]
    assert B.plan({"weekly": ["2026-W52"], "monthly": ["2026-12"]}, dt.date(2026, 12, 24)) == ([], [])
    assert B.plan({"weekly": ["notes"], "monthly": []}, dt.date(2026, 12, 24)) == (["weekly/2026-W52", "monthly/2026-12"], [])   # never touches other names


def test_a_copy_can_be_restored_and_is_checked_both_ways(bucket, tmp_path):
    src = _state(tmp_path / "state")
    B.save(src, dt.date(2026, 12, 24))
    assert sorted(p.name for p in (bucket / "backup").iterdir()) == ["monthly", "weekly"]
    assert B.restore("weekly/2026-W52", tmp_path / "restored") == 0
    assert pd.read_parquet(tmp_path / "restored" / "revisions.parquet").equals(pd.read_parquet(src / "revisions.parquet"))
    assert B.restore("../state", tmp_path / "x") == 2 and not (tmp_path / "x").exists()


def test_a_damaged_state_is_neither_saved_nor_restored_and_removes_nothing(bucket, tmp_path):
    for w in range(40, 52):
        _state(bucket / "backup" / "weekly" / f"2026-W{w}")
    bad = _state(tmp_path / "state", snaps=("s1",))
    with pytest.raises(ValueError, match="does not list"):
        B.save(bad, dt.date(2026, 12, 24))
    assert len(list((bucket / "backup" / "weekly").iterdir())) == 12
    (bucket / "backup" / "weekly" / "2026-W51" / "snapshots.json").unlink()
    with pytest.raises(ValueError, match="missing"):
        B.restore("weekly/2026-W51", tmp_path / "restored")
    assert not (tmp_path / "restored").exists()


def test_issues_are_not_repeated_without_news():
    now = dt.datetime(2026, 12, 24, tzinfo=dt.timezone.utc)
    issue = {"body": "names:\n- X", "createdAt": "2026-12-16T00:00:00Z", "comments": [{"body": "Still occurring.\n\nnames:\n- X", "createdAt": "2026-12-23T00:00:00Z"}]}
    assert not I.worth_a_comment(issue, "names:\n- X", now)
    assert I.worth_a_comment(issue, "names:\n- X\n- Y", now)
    assert I.worth_a_comment({**issue, "comments": []}, "names:\n- X", now)   # eight days without a word: a reminder


def test_settled_issues_are_closed_and_others_left_alone():
    lab = lambda *n: [{"name": x} for x in n]  # noqa: E731
    issues = [{"number": 15, "title": I.FAILED_TITLE, "labels": lab("pipeline")}, {"number": 16, "title": "[pipeline] Unmapped disease names in event reports", "labels": lab("pipeline", "unmapped-disease")},
              {"number": 20, "title": "[pipeline] Source failure: x", "labels": lab("pipeline", "source-failure")}, {"number": 21, "title": "A person's issue", "labels": []}]
    assert [n for n, _ in I.settled(issues, set())] == [15, 16]
    assert [n for n, _ in I.settled(issues, {issues[1]["title"]})] == [15]


def test_workflows_pin_every_action_and_tool_version():
    import re
    for f in (ROOT / ".github" / "workflows").glob("*.yml"):
        t = f.read_text(encoding="utf-8")
        for u in re.findall(r"uses:\s*(\S+)", t):
            assert u.startswith("./") or re.search(r"@[0-9a-f]{40}$", u), f"{f.name}: {u}"
        assert not re.search(r"wrangler@(?!\d+\.\d+\.\d+)", t), f.name


# ----------------------------------------------------------------------------- state between runs

S = _load("state_store")
NOW = dt.datetime(2026, 12, 26, 5, 17, tzinfo=dt.timezone.utc)


@pytest.fixture
def store(tmp_path, monkeypatch):
    """The private bucket as a folder, with the calls the state store makes. ``calls`` can be told to fail."""
    import fnmatch
    import shutil
    root = tmp_path / "bucket"
    root.mkdir()
    calls = {"fail": None, "log": []}

    def local(u):
        assert not u.startswith("s3://") or u.startswith("s3://private/"), "only the private bucket may be used"
        return root / u.removeprefix("s3://private/") if u.startswith("s3://") else Path(u)

    def fake(*a):
        calls["log"].append(a)
        if calls["fail"] and calls["fail"](a):
            raise subprocess.CalledProcessError(1, "aws", stderr="connection lost")
        cmd, *rest = a
        if cmd == "ls":
            p = local(rest[0])
            hits = [x for x in p.parent.iterdir() if x.name.startswith(p.name)] if not rest[0].endswith("/") and p.parent.exists() else (list(p.iterdir()) if p.exists() else [])
            if not hits:
                raise subprocess.CalledProcessError(1, "aws", stderr="")
            return "\n".join(f"2026-12-26 05:17:00 10 {x.name}" for x in sorted(hits))
        if cmd == "cp":
            src, dst = rest[0], rest[1]
            if dst == "-":
                return local(src).read_text()
            local(dst).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(local(src), local(dst))
        if cmd == "sync":
            src, dst = local(rest[0]), local(rest[1])
            inc = [rest[i + 1] for i, x in enumerate(rest) if x == "--include"]
            for f in (x for x in src.rglob("*") if x.is_file()) if src.exists() else []:
                rel = str(f.relative_to(src))
                if "--exclude" in rest and not any(fnmatch.fnmatch(rel, p) for p in inc):
                    continue
                (dst / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(f, dst / rel)
        if cmd == "rm":
            assert "/packs/" in rest[0]
            local(rest[0]).unlink()
        return ""
    monkeypatch.setattr(S, "aws", fake)
    monkeypatch.setenv("R2_STATE_BUCKET", "private")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    (tmp_path / "out").touch()
    return root, calls, lambda: (tmp_path / "out").read_text().split()[-1]


def _work(root: Path, snaps=("s1", "s2")):
    _state(root / "state", snaps)
    (root / "state" / "raw" / "d").mkdir(parents=True, exist_ok=True)
    for h in ("aaa", "old"):
        (root / "state" / "raw" / "d" / f"{h}.json").write_text(h)
    (root / "state" / "last_fetch").mkdir(exist_ok=True)
    (root / "state" / "last_fetch" / "d.json").write_text(json.dumps([{"dataset_id": "d", "raw_file_hash": "aaa"}]))
    v1 = root / "site" / "public" / "data" / "v1"
    for n in ("snapshots", "weekly", "events", "ts"):
        (v1 / n).mkdir(parents=True, exist_ok=True)
    (v1 / "snapshots" / f"{snaps[-1]}.json").write_text(json.dumps({"raw_files": []}))
    (v1 / "weekly" / "2026-W52.json").write_text("{}")
    (v1 / "ts" / "big.json").write_text("{}")
    (v1 / "manifest.json").write_text(json.dumps({"snapshot_id": snaps[-1]}))
    (v1 / "events" / "report_ids.json").write_text(json.dumps({"report_ids": ["a"]}))
    return root


def test_state_comes_back_whole_and_only_the_needed_raw_files(store, tmp_path):
    _, _, behind = store
    S.save(_work(tmp_path / "a"), NOW, "1")
    S.restore(tmp_path / "b")
    b = tmp_path / "b"
    assert pd.read_parquet(b / "state" / "revisions.parquet").equals(pd.read_parquet(tmp_path / "a" / "state" / "revisions.parquet"))
    assert sorted(p.name for p in (b / "state" / "raw" / "d").iterdir()) == ["aaa.json"]
    assert (b / "site/public/data/v1/weekly/2026-W52.json").exists() and not (b / "site/public/data/v1/ts").exists()
    assert behind() == "behind=true"          # nothing was deployed yet
    S.mark_deployed(tmp_path / "a", NOW)
    S.restore(tmp_path / "c")
    assert behind() == "behind=false"


@pytest.mark.parametrize("step", ["raw", "tar.gz", "current.json"])
def test_a_save_that_stops_half_way_leaves_the_previous_state_in_use(store, tmp_path, step):
    _, calls, _ = store
    S.save(_work(tmp_path / "a"), NOW, "1")
    calls["fail"] = lambda a: a[0] in ("cp", "sync") and any(str(x).startswith("s3://") and step in str(x) for x in a[2:3])
    with pytest.raises(subprocess.CalledProcessError):
        S.save(_work(tmp_path / "a2", ("s1", "s2", "s3")), NOW + dt.timedelta(hours=12), "2")
    calls["fail"] = None
    S.restore(tmp_path / "b")
    assert len(json.loads((tmp_path / "b/state/snapshots.json").read_text())) == 2


def test_missing_damaged_or_shorter_state_stops_the_run(store, tmp_path):
    bucket, calls, _ = store
    with pytest.raises(SystemExit, match="no usable state"):      # an empty bucket is not a fresh start
        S.restore(tmp_path / "x")
    S.save(_work(tmp_path / "a", ("s1", "s2", "s3")), NOW, "1")
    with pytest.raises(SystemExit, match="refusing"):
        S.save(_work(tmp_path / "short"), NOW, "2")
    S.save(_work(tmp_path / "short"), NOW + dt.timedelta(hours=1), "3", allow_fewer=True)
    cur = json.loads((bucket / "packs/current.json").read_text())
    (bucket / "packs" / cur["key"]).write_bytes(b"damaged")
    with pytest.raises(SystemExit, match="damaged"):
        S.restore(tmp_path / "y")
    (bucket / "packs/current.json").unlink()
    with pytest.raises(SystemExit, match="current.json is missing"):
        S.restore(tmp_path / "z")
    calls["fail"] = lambda a: a[0] == "ls"                         # a network error is not "nothing there"
    with pytest.raises(subprocess.CalledProcessError):
        S.restore(tmp_path / "w")


def test_two_runs_from_the_same_state_cannot_overwrite_each_other(store, tmp_path):
    S.save(_work(tmp_path / "a"), NOW, "1")
    S.save(_work(tmp_path / "b", ("s1", "s2", "s3")), NOW + dt.timedelta(hours=1), "2")
    with pytest.raises(SystemExit, match="another run"):
        S.save(_work(tmp_path / "c", ("s1", "s2", "s4")), NOW + dt.timedelta(hours=2), "3")


def test_the_alarm_is_closed_although_it_has_no_label(monkeypatch, tmp_path):
    """The timer and the CI gate open their issues without a label."""
    monkeypatch.setattr(I, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["open_issues.py", "--run-ok"])
    issues = [{"number": n, "title": t, "labels": [], "createdAt": "2026-12-24T00:00:00Z", "body": "", "comments": []} for n, t in ((1, I.ALARM_TITLE), (2, I.PAUSED_TITLE), (3, "A person's issue"))]
    closed = []

    def gh(*a):
        if a[:2] == ("issue", "list"):
            return json.dumps([] if "--label" in a else issues)
        if a[:2] == ("issue", "close"):
            closed.append(a[2])
        return ""
    monkeypatch.setattr(I, "gh", gh)
    I.main()
    assert closed == ["1", "2"]


def test_the_earlier_layout_is_read_once_and_ten_archives_are_kept(store, tmp_path):
    import shutil
    bucket, _, _ = store
    a = _work(tmp_path / "a")
    shutil.copytree(a / "state", bucket / "state")
    shutil.copytree(a / "site/public/data/v1", bucket / "published/data/v1")
    S.restore(tmp_path / "b")
    assert (tmp_path / "b/site/public/data/v1/snapshots/s2.json").exists()
    for i in range(13):
        S.save(tmp_path / "b", NOW + dt.timedelta(hours=i), str(i))
    packs = sorted(p.name for p in (bucket / "packs").glob("*.tar.gz"))
    assert len(packs) == 10 and json.loads((bucket / "packs/current.json").read_text())["key"] == packs[-1]


def test_the_notice_check_fails_visibly_when_it_cannot_read_the_known_notices(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(ROOT / "pipeline"))
    from uo import notice_check as N
    f = tmp_path / "known.json"
    f.write_text(json.dumps({"report_ids": ["x"]}))
    monkeypatch.setenv("UO_KNOWN_NOTICES", str(f))
    assert N.known_ids(get=None) == ["x"]
    f.unlink()
    monkeypatch.setattr(N, "known_ids", lambda: (_ for _ in ()).throw(OSError("403")))
    assert N.main() == 1


def test_no_metadata_file_puts_one_license_on_everybody_elses_data():
    import json
    root = Path(__file__).resolve().parents[2]
    zen = json.loads((root / ".zenodo.json").read_text())
    assert "license" not in zen and "/en/sources" in zen["description"]
    assert "creativecommons.org/licenses/by/4.0" not in (root / "pipeline" / "uo" / "export.py").read_text()


def test_the_disease_list_has_no_unknown_keys_and_no_name_cut_at_a_comma():
    from uo import core
    known = {"id", "name", "icd11", "mesh", "data_type", "aliases", "seasonal", "cadence", "datasets", "default_series", "rate_metric", "country_spread", "headline_breakdown", "recent_series", "map_metric", "seasonal_check"}
    for d in core.load_diseases()["diseases"]:
        assert set(d) <= known, (d["id"], set(d) - known)
        assert d["name"].count("(") == d["name"].count(")") and all(isinstance(a, str) for a in d["aliases"]), d["id"]
