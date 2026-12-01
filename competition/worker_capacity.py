"""Host-owned memory and CPU admission limits for persistent paper execution slots."""

from pathlib import Path
from typing import Mapping

GIB = 1024**3
SCHEMA = "claims_worker_control_v2"
FIELDS = {"memory_per_job_bytes", "host_reserved_memory_bytes", "max_parallel_jobs"}


def validate_capacity_config(config: Mapping) -> None:
    validate_cpu_config(config)
    limits = {
        "memory_per_job_bytes": (256 * 1024**2, 1024 * GIB),
        "host_reserved_memory_bytes": (GIB, 1024 * GIB),
        "max_parallel_jobs": (1, 64),
    }
    if any(
        type(config.get(k)) is not int or not lo <= config[k] <= hi
        for k, (lo, hi) in limits.items()
    ):
        raise ValueError("worker memory admission configuration is invalid")


def memory_info(path: Path = Path("/proc/meminfo")) -> tuple[int, int]:
    values = {}
    for line in path.read_text().splitlines():
        key, _, value = line.partition(":")
        if key in {"MemTotal", "MemAvailable"}:
            values[key] = int(value.strip().split()[0]) * 1024
    total, available = values["MemTotal"], values["MemAvailable"]
    if not 0 <= available <= total:
        raise ValueError("worker memory information is invalid")
    return total, available


def memory_slots(config: Mapping, total: int, available: int) -> tuple[int, int]:
    """Reserve the full hard limit per job, plus host headroom; never overcommit."""
    validate_capacity_config(config)
    size, reserve = config["memory_per_job_bytes"], config["host_reserved_memory_bytes"]
    slots = min(config["max_parallel_jobs"], max(0, (total - reserve) // size))
    admissions = min(slots, max(0, (available - reserve) // size))
    return slots, admissions


CPU_BUDGET_FIELDS = {'cpu_per_job_millis', 'host_reserved_cpu_millis'}
CPU_SHARING_FIELDS = {'cpu_quota_per_job_millis', 'cpu_slice'}
CPU_FIELDS = CPU_BUDGET_FIELDS | CPU_SHARING_FIELDS


def validate_cpu_config(config: Mapping) -> None:
    present = CPU_FIELDS & set(config)
    if not present:
        return
    if not CPU_BUDGET_FIELDS <= present:
        raise ValueError('worker CPU admission requires both CPU budget fields')
    for name, lower in (('cpu_per_job_millis', 100), ('host_reserved_cpu_millis', 0)):
        if type(config[name]) is not int or not lower <= config[name] <= 1_024_000:
            raise ValueError('worker CPU admission configuration is invalid')

    sharing = present & CPU_SHARING_FIELDS
    if sharing:
        if sharing != CPU_SHARING_FIELDS:
            raise ValueError('worker CPU sharing requires a hard quota and aggregate slice')
        quota = config['cpu_quota_per_job_millis']
        if type(quota) is not int or not config['cpu_per_job_millis'] <= quota <= 1_024_000:
            raise ValueError('worker CPU sharing quota is invalid')
        if config['cpu_slice'] != 'claims-worker-packages.slice':
            raise ValueError('worker CPU sharing slice is invalid')


def cgroup_cpu_millis(cgroup_file=Path('/proc/self/cgroup'), mountinfo=Path('/proc/self/mountinfo')):
    """Return the tightest visible cgroup-v2 ancestor quota, or None if unlimited.

    CPU-aware workers require the unified hierarchy. Malformed/unreadable quota
    files fail closed instead of silently treating a constrained VM as unlimited.
    """
    import re
    from pathlib import PurePosixPath
    entries = [line[3:] for line in cgroup_file.read_text().splitlines() if line.startswith('0::')]
    if len(entries) != 1:
        raise ValueError('CPU-aware worker requires a readable unified cgroup hierarchy')
    location = PurePosixPath(entries[0])
    if not location.is_absolute() or '..' in location.parts:
        raise ValueError('Invalid CPU cgroup location')
    mounts = []
    for line in mountinfo.read_text().splitlines():
        left, separator, right = line.partition(' - ')
        if separator and right.split()[0] == 'cgroup2':
            parts = left.split()
            unescape = lambda s: re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), s)
            mounts.append((PurePosixPath(unescape(parts[3])), Path(unescape(parts[4]))))
    if len(mounts) != 1:
        raise ValueError('CPU-aware worker requires one visible cgroup-v2 mount')
    root, mount = mounts[0]
    if location == PurePosixPath('/'):
        relative = PurePosixPath('.')  # A cgroup namespace can expose its root as /.
    else:
        try:
            relative = location.relative_to(root)
        except ValueError as exc:
            raise ValueError('CPU cgroup lies outside the visible mount') from exc
    current = mount.joinpath(*relative.parts)
    limits = []
    while True:
        quota_file = current / 'cpu.max'
        if quota_file.exists():
            values = quota_file.read_text().split()
            if len(values) != 2 or not values[1].isdigit() or int(values[1]) <= 0:
                raise ValueError('Invalid cgroup CPU quota')
            quota, period = values
            if quota != 'max':
                if not quota.isdigit() or int(quota) <= 0:
                    raise ValueError('Invalid cgroup CPU quota')
                limits.append(int(quota) * 1000 // int(period))
        if current == mount:
            break
        current = current.parent
    return min(limits) if limits else None


def cpu_info() -> int:
    """Effective milli-CPUs: online CPUs, process affinity and ancestor quotas."""
    import os
    online = os.cpu_count()
    if online is None or online < 1:
        raise ValueError('Cannot determine worker CPU count')
    affinity = len(os.sched_getaffinity(0))
    if affinity < 1:
        raise ValueError('Worker has no allowed CPUs')
    capacity = min(online, affinity) * 1000
    quota = cgroup_cpu_millis()
    return min(capacity, quota) if quota is not None else capacity


def admission_slots(config: Mapping, total: int, available: int, *, cpu_millis=None) -> tuple[int, int]:
    """Intersect host memory, configured ceiling and the optional CPU budget."""
    count, admissions = memory_slots(config, total, available)
    validate_cpu_config(config)
    if 'cpu_per_job_millis' in config:
        capacity = cpu_info() if cpu_millis is None else cpu_millis
        if type(capacity) is not int or capacity < 0:
            raise ValueError('Invalid effective CPU capacity')
        cpu_slots = max(0, capacity - config['host_reserved_cpu_millis']) // config['cpu_per_job_millis']
        count = min(count, cpu_slots)
        admissions = min(admissions, count)
    return count, admissions


def cpu_properties(config: Mapping) -> list[str]:
    """Hard cgroup ceiling for the whole package, including its subprocesses."""
    validate_cpu_config(config)
    if 'cpu_per_job_millis' not in config:
        return []
    from decimal import Decimal
    quota = config.get('cpu_quota_per_job_millis', config['cpu_per_job_millis'])
    return (["--slice=" + config['cpu_slice']] if 'cpu_slice' in config else []) + [
        '--property=CPUQuota=' + str(Decimal(quota) / 10) + '%']
