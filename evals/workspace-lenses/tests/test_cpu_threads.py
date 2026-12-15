"""cpu_threads.py reads the cgroup CPU quota (v2 and v1) and caps the CPU count with it."""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "data" / "scripts" / "workspace-lenses"))

from cpu_threads import available_cpus, cgroup_cpu_quota  # noqa: E402


def test_v2_quota(tmp_path):
    (tmp_path / "cpu.max").write_text("1020000 100000\n")
    assert cgroup_cpu_quota(tmp_path, own="/") == 10


def test_v2_quota_below_one_cpu(tmp_path):
    (tmp_path / "cpu.max").write_text("50000 100000\n")
    assert cgroup_cpu_quota(tmp_path, own="/") == 1


def test_v2_nested_cgroup_takes_smallest(tmp_path):
    (tmp_path / "cpu.max").write_text("800000 100000\n")
    scope = tmp_path / "user.slice" / "run.scope"
    scope.mkdir(parents=True)
    (tmp_path / "user.slice" / "cpu.max").write_text("max 100000\n")
    (scope / "cpu.max").write_text("300000 100000\n")
    assert cgroup_cpu_quota(tmp_path, own="/user.slice/run.scope") == 3
    assert cgroup_cpu_quota(tmp_path, own="/user.slice") == 8


def test_v2_no_quota(tmp_path):
    (tmp_path / "cpu.max").write_text("max 100000\n")
    assert cgroup_cpu_quota(tmp_path, own="/") is None


def test_v1_quota(tmp_path):
    cpu = tmp_path / "cpu"
    cpu.mkdir()
    (cpu / "cpu.cfs_quota_us").write_text("400000\n")
    (cpu / "cpu.cfs_period_us").write_text("100000\n")
    assert cgroup_cpu_quota(tmp_path, own="/") == 4


def test_v1_no_quota(tmp_path):
    cpu = tmp_path / "cpu"
    cpu.mkdir()
    (cpu / "cpu.cfs_quota_us").write_text("-1\n")
    (cpu / "cpu.cfs_period_us").write_text("100000\n")
    assert cgroup_cpu_quota(tmp_path, own="/") is None


def test_no_cgroup(tmp_path):
    assert cgroup_cpu_quota(tmp_path, own="/") is None


def test_available_cpus_capped_by_quota(tmp_path):
    (tmp_path / "cpu.max").write_text("100000 100000\n")
    assert available_cpus(tmp_path) == 1
    assert available_cpus(tmp_path / "missing") >= 1
