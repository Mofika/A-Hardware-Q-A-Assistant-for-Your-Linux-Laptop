"""--no-llm mode: keyword router + deterministic plain-language answers.

Same tools, parsers, allow-list and permissions as the LLM mode; only the
"choose tool" and "write answer" steps are rule-based instead of model-based.
"""
import json
import re

ROUTES = [
    (r"upgrade|slot|maximum|max\b|add .*ram|more ram|expand", ["get_memory_slots"]),
    (r"\bram\b|memory|swap", ["get_memory_usage"]),
    (r"cpu|processor|core|thread", ["get_cpu_info"]),
    (r"ssd|nvme|hdd|disk|storage|drive", ["get_storage"]),
    (r"gpu|graphic|nvidia|video", ["get_gpu_info"]),
    (r"battery|charge", ["get_battery"]),
    (r"\bos\b|distro|kernel|bios|model|laptop|machine|motherboard", ["get_system_info"]),
]


def _gb(mb):
    return f"{mb / 1024:.1f}".rstrip("0").rstrip(".") + " GB"


def _fmt_memory_usage(r):
    return (f"The system sees {_gb(r['total_mb'])} of RAM, with {_gb(r['available_mb'])} currently available"
            f" (swap: {_gb(r['swap_total_mb'])}).")


def _fmt_memory_slots(r):
    if r.get("limited"):
        return (f"I can only see {_gb(r['total_mb'])} of usable RAM. I cannot determine the number of slots "
                "or the maximum supported capacity (needs dmidecode with root access).")
    text = f"You have {_gb(r['installed_total_mb'])} in {r['used_slots']} of {r['total_slots']} slots."
    if r.get("maximum_capacity_mb"):
        text += f" The board supports up to {_gb(r['maximum_capacity_mb'])}."
        if r["free_slots"] and r.get("largest_standard_module_gb_estimate"):
            text += (f" You can add a stick of up to about "
                     f"{r['largest_standard_module_gb_estimate']} GB (estimate).")
        elif not r["free_slots"]:
            text += " All slots are in use, so you would have to replace existing sticks."
    else:
        text += " The firmware did not report a maximum capacity."
    return text


def _fmt_cpu(r):
    parts = [r.get("model_name") or "Unknown CPU"]
    if r.get("physical_cores"):
        parts.append(f"{r['physical_cores']} cores / {r.get('logical_cpus')} threads")
    elif r.get("logical_cpus"):
        parts.append(f"{r['logical_cpus']} logical CPUs")
    if r.get("max_mhz"):
        parts.append(f"max {r['max_mhz'] / 1000:.2f} GHz")
    return ", ".join(parts) + "."


def _fmt_storage(r):
    return "\n".join(f"- {d['name']}: {d['model'] or 'unknown model'}, {d['size_gb']} GB - {d['kind']}"
                     for d in r["disks"]) or "No physical disks found."


def _fmt_gpu(r):
    lines = [f"- {g['description']} ({g['class']})" for g in r["gpus"]]
    for n in r.get("nvidia_details", []):
        lines.append(f"- NVIDIA details: {n['name']}, {n['memory_total']}, driver {n['driver_version']}")
    return "\n".join(lines) or "No graphics adapter reported."


def _fmt_battery(r):
    out = []
    for b in r["batteries"]:
        s = f"{b['name']}: {b['percent']}% ({b['status']})"
        if b.get("health_percent"):
            s += f", health {b['health_percent']}% of design capacity"
        out.append(s)
    return "\n".join(out)


def _fmt_system(r):
    m, o = r.get("machine", {}), r.get("os") or {}
    return (f"{m.get('vendor', 'Unknown vendor')} {m.get('model', '')}".strip()
            + f" | {o.get('name', 'unknown OS')} | kernel {r['kernel']} | {r['architecture']}")


FORMATTERS = {
    "get_memory_usage": _fmt_memory_usage, "get_memory_slots": _fmt_memory_slots,
    "get_cpu_info": _fmt_cpu, "get_storage": _fmt_storage, "get_gpu_info": _fmt_gpu,
    "get_battery": _fmt_battery, "get_system_info": _fmt_system,
}


def render(name: str, result: dict) -> str:
    if "error" in result:
        return f"I could not read that ({result['error']})."
    if "unavailable" in result:
        return f"I cannot determine this: {result['unavailable']}."
    try:
        text = FORMATTERS[name](result)
    except (KeyError, TypeError):
        text = json.dumps(result, indent=2)
    notes = result.get("notes", [])
    # keep honesty notes (VM, unknown limits); skip the generic ones
    extra = [n for n in notes if re.search(r"virtual|WSL|UNKNOWN|soldered|inaccurate|estimate", n, re.I)]
    return text + ("\n  note: " + "\n  note: ".join(extra) if extra else "")


class OfflineRouter:
    def __init__(self, registry, raw: bool = False):
        self.registry, self.raw = registry, raw

    def reset(self):
        pass

    def ask(self, text: str, on_tool=None) -> str:
        wanted = []
        for pattern, tools in ROUTES:
            if re.search(pattern, text, re.I):
                wanted += [t for t in tools if t not in wanted]
        if not wanted:
            return "I only understand hardware keywords: ram, upgrade, cpu, ssd/nvme, gpu, battery, os/bios."
        out = []
        for name in wanted:
            if on_tool:
                on_tool(name, {})
            result = self.registry.call(name, {})
            out.append(json.dumps(result, indent=2) if self.raw else render(name, result))
        return "\n".join(out)
