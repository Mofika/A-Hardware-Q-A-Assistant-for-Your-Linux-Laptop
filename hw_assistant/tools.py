"""Tool registry: the ONLY surface the LLM can touch.

Each tool is a Python function with a JSON-schema for its (few) parameters.
The registry validates arguments, runs the tool, caches the result and
never raises - errors come back as {"error": ...} so the LLM can report them.
"""
import glob
import json
import os
import platform
import time
from dataclasses import dataclass, field
from typing import Callable

from . import parsers
from .executor import CommandError, find_binary, run_allowed

EMPTY_PARAMS = {"type": "object", "properties": {}, "required": []}


def _read(path):
    try:
        with open(path, "r", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ tools
def get_cpu_info() -> dict:
    try:
        return {"source": "lscpu", **parsers.parse_lscpu(run_allowed("lscpu", []))}
    except CommandError:
        txt = _read("/proc/cpuinfo")  # fallback hierarchy: lscpu -> /proc/cpuinfo
        if txt:
            return {"source": "/proc/cpuinfo", "limited": True, **parsers.parse_cpuinfo(txt)}
        return {"unavailable": "lscpu is missing and /proc/cpuinfo is unreadable"}


def get_memory_usage() -> dict:
    txt = _read("/proc/meminfo")
    if not txt:
        return {"unavailable": "/proc/meminfo is unreadable"}
    return {"source": "/proc/meminfo", **parsers.parse_meminfo(txt),
            "notes": ["total_mb is what the OS can use; it is slightly below the installed RAM."]}


def get_memory_slots(include_empty_slots: bool = True) -> dict:
    try:
        data = parsers.parse_dmidecode_memory(run_allowed("dmidecode", ["-t", "memory"]))
        if not include_empty_slots:
            data.pop("empty_slots", None)
        return data
    except (CommandError, ValueError) as e:
        # Fallback hierarchy: dmidecode (root) -> /proc/meminfo (no root, much less detail)
        mem = parsers.parse_meminfo(_read("/proc/meminfo") or "")
        return {
            "source": "/proc/meminfo", "limited": True, **mem,
            "notes": [f"Slot layout and maximum supported RAM are UNKNOWN: dmidecode could not be used ({e}). "
                      "Do not guess them; tell the user this needs the sudoers rule from the README."],
        }


def get_storage() -> dict:
    out = run_allowed("lsblk", ["-J", "-b", "-d", "-o", "NAME,SIZE,TYPE,MODEL,ROTA,TRAN"])
    disks = parsers.parse_lsblk(out)
    result = {"source": "lsblk", "disks": disks}
    if any(d["kind"].startswith("virtual") for d in disks):
        result["notes"] = ["Running in a virtual machine (e.g. WSL2): disk type (NVMe/SSD/HDD) of the "
                           "host cannot be determined from here. Do not guess it."]
    return result


def get_gpu_info() -> dict:
    result = {"source": "lspci", "gpus": parsers.parse_lspci_gpus(run_allowed("lspci", []))}
    if not result["gpus"]:
        result["notes"] = ["lspci lists no display controller (could be a VM or an ARM SoC)."]
    if find_binary("nvidia-smi"):
        try:
            result["nvidia_details"] = parsers.parse_nvidia_smi(run_allowed(
                "nvidia-smi", ["--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"]))
        except CommandError as e:
            result.setdefault("notes", []).append(f"nvidia-smi failed: {e}")
    return result


def get_battery() -> dict:
    bats = []
    for p in sorted(glob.glob("/sys/class/power_supply/BAT*")):
        def r(n, p=p):
            return _read(os.path.join(p, n))
        full = _int(r("energy_full") or r("charge_full"))
        design = _int(r("energy_full_design") or r("charge_full_design"))
        bats.append({
            "name": os.path.basename(p), "status": r("status"), "percent": _int(r("capacity")),
            "health_percent": round(100 * full / design) if full and design else None,
            "cycle_count": _int(r("cycle_count")), "technology": r("technology"),
        })
    if not bats:
        return {"unavailable": "no battery found under /sys/class/power_supply"}
    return {"source": "/sys/class/power_supply", "batteries": bats}


def get_system_info() -> dict:
    dmi_files = {"vendor": "sys_vendor", "model": "product_name", "board": "board_name",
                 "bios_version": "bios_version", "bios_date": "bios_date"}
    machine = {k: v for k, f in dmi_files.items() if (v := _read(f"/sys/class/dmi/id/{f}"))}
    osr = _read("/etc/os-release")
    return {"source": "/sys/class/dmi/id, /etc/os-release", "machine": machine,
            "os": parsers.parse_os_release(osr) if osr else None,
            "kernel": platform.release(), "architecture": platform.machine()}


# ------------------------------------------------------------------ registry
@dataclass
class Tool:
    name: str
    description: str
    func: Callable
    parameters: dict = field(default_factory=lambda: EMPTY_PARAMS)
    requires: tuple = ()      # binaries that must exist, else the tool is not offered
    ttl: float | None = None  # seconds to cache; None = static hardware, cache for the session


ALL_TOOLS = [
    Tool("get_system_info",
         "Laptop make/model, motherboard, BIOS version/date, Linux distro, kernel and CPU architecture.",
         get_system_info),
    Tool("get_cpu_info",
         "CPU model, architecture, physical cores, logical threads, max clock speed and cache.",
         get_cpu_info),
    Tool("get_memory_usage",
         "RAM the OS currently sees: total, available and swap. Use for 'how much RAM do I have' "
         "and 'how much memory is free'. Does NOT know about slots or upgrade limits.",
         get_memory_usage, ttl=10),
    Tool("get_memory_slots",
         "Physical RAM layout: total/used/free memory slots, installed module sizes and speeds, the maximum "
         "RAM the motherboard supports and an estimate of the largest stick that could be added. "
         "Use for any RAM upgrade/expansion question.",
         get_memory_slots,
         parameters={"type": "object", "properties": {"include_empty_slots": {
             "type": "boolean", "description": "Also list the empty slots (default true)."}}, "required": []}),
    Tool("get_storage",
         "Physical disks: model, size, and whether each is NVMe SSD, SATA/other SSD or HDD.",
         get_storage, requires=("lsblk",)),
    Tool("get_gpu_info",
         "Graphics adapters (integrated and discrete) with vendor; NVIDIA VRAM and driver when nvidia-smi exists.",
         get_gpu_info, requires=("lspci",)),
    Tool("get_battery",
         "Battery charge percent, charging status, cycle count and health (full capacity vs design).",
         get_battery, ttl=15),
]


def _validate(schema: dict, args) -> dict:
    """Strict argument validation. Extend with enum/regex checks for any string parameter."""
    if not isinstance(args, dict):
        raise ValueError("arguments must be a JSON object")
    props = schema.get("properties", {})
    clean = {}
    for key, value in args.items():
        if key not in props:
            raise ValueError(f"unexpected argument '{key}'")
        if props[key].get("type") == "boolean":
            if isinstance(value, str) and value.lower() in ("true", "false"):
                value = value.lower() == "true"
            if not isinstance(value, bool):
                raise ValueError(f"argument '{key}' must be a boolean")
        clean[key] = value
    return clean


class ToolRegistry:
    def __init__(self):
        self._tools = {t.name: t for t in ALL_TOOLS if all(find_binary(b) for b in t.requires)}
        self.missing = {t.name: t.requires for t in ALL_TOOLS if t.name not in self._tools}
        self._cache: dict = {}

    @property
    def names(self):
        return sorted(self._tools)

    def schemas(self) -> list:
        return [{"type": "function",
                 "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
                for t in self._tools.values()]

    def describe(self) -> str:
        lines = [f"  {t.name:18} {t.description}" for t in self._tools.values()]
        lines += [f"  {n:18} UNAVAILABLE (needs: {', '.join(req)})" for n, req in self.missing.items()]
        return "\n".join(lines)

    def call(self, name: str, args=None) -> dict:
        tool = self._tools.get(name)
        if tool is None:  # includes anything like "run_command" the model might invent
            return {"error": f"unknown or unavailable tool '{name}'", "available_tools": self.names}
        try:
            args = _validate(tool.parameters, args or {})
        except ValueError as e:
            return {"error": str(e)}

        key = (name, json.dumps(args, sort_keys=True))
        hit = self._cache.get(key)
        if hit and (tool.ttl is None or time.time() - hit[0] < tool.ttl):
            return hit[1]
        try:
            result = tool.func(**args)
        except Exception as e:  # never let a tool crash the chat loop
            result = {"error": f"{type(e).__name__}: {e}"}
        if "error" not in result:
            self._cache[key] = (time.time(), result)
        return result
