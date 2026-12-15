"""Caps torch's CPU threads to the CPUs this process may use.

torch starts one intra-op thread per core of the host. In a container with a CPU quota (a RunPod
pod sees all of the host's cores but may use only a few), those threads thrash on small CPU tensor
ops: in the probe swap eval this made a run take more than an hour instead of minutes. Scores do
not change. OMP_NUM_THREADS, when set, wins.
"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path

logger = logging.getLogger(__name__)

CGROUP = Path("/sys/fs/cgroup")


def own_cgroup_v2() -> str:
    """This process's cgroup v2 path, e.g. "/user.slice/x.scope", or "/" if unknown."""
    try:
        for line in Path("/proc/self/cgroup").read_text().splitlines():
            if line.startswith("0::"):
                return line[3:] or "/"
    except OSError:
        pass
    return "/"


def cgroup_cpu_quota(root: Path = CGROUP, own: str | None = None) -> int | None:
    """The CPU quota of this process's cgroup, in whole CPUs (at least 1), or None if it has none.

    cgroup v2: the smallest cpu.max of the process's cgroup and its parents (in a container,
    `root` itself is the container's cgroup). cgroup v1: cpu.cfs_quota_us / cpu.cfs_period_us."""
    if (root / "cpu.max").is_file() or (root / "cgroup.controllers").is_file():
        quotas = []
        group = root / (own if own is not None else own_cgroup_v2()).lstrip("/")
        for path in [group, *group.parents]:
            cpu_max = path / "cpu.max"
            if cpu_max.is_file():
                quota, _, period = cpu_max.read_text().strip().partition(" ")
                if quota != "max" and period:
                    quotas.append(max(1, math.floor(int(quota) / int(period))))
            if path == root:
                break
        return min(quotas) if quotas else None
    for v1 in (root / "cpu", root / "cpu,cpuacct", root):
        quota_file, period_file = v1 / "cpu.cfs_quota_us", v1 / "cpu.cfs_period_us"
        if quota_file.is_file() and period_file.is_file():
            quota, period = int(quota_file.read_text()), int(period_file.read_text())
            if quota <= 0 or period <= 0:
                return None
            return max(1, math.floor(quota / period))
    return None


def available_cpus(root: Path = CGROUP) -> int:
    """The CPUs this process may use: its CPU affinity, capped by the cgroup quota."""
    try:
        cpus = len(os.sched_getaffinity(0))
    except AttributeError:  # not on Linux
        cpus = os.cpu_count() or 1
    try:
        quota = cgroup_cpu_quota(root)
    except (OSError, ValueError):
        quota = None
    return min(cpus, quota) if quota else cpus


def cap_torch_threads() -> int:
    """Caps torch's intra-op threads at `available_cpus()`, unless OMP_NUM_THREADS is set. Call it
    before any torch work. Returns torch's thread count."""
    import torch as t

    if os.environ.get("OMP_NUM_THREADS"):
        logger.info("torch CPU threads: %d (OMP_NUM_THREADS)", t.get_num_threads())
        return t.get_num_threads()
    # torch's default (one thread per physical core) is fine when the process may use them all.
    n = min(t.get_num_threads(), available_cpus())
    t.set_num_threads(n)
    logger.info("torch CPU threads: %d", n)
    return n
