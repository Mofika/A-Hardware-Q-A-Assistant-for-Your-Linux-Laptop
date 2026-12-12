"""Pure functions: raw command/file output -> normalised dicts.

No I/O in this module, so every parser is unit-testable with sample text.
"""
import json
import re

_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(kB|KiB|MB|MiB|GB|GiB|TB|TiB)\s*$", re.I)
_UNIT_MB = {"kb": 1 / 1024, "kib": 1 / 1024, "mb": 1, "mib": 1,
            "gb": 1024, "gib": 1024, "tb": 1024 * 1024, "tib": 1024 * 1024}
STANDARD_MODULE_GB = [2, 4, 8, 16, 32, 64, 128]
SOLDERED_FORM_FACTORS = {"row of chips", "chip", "die"}


def size_to_mb(text):
    """'16 GB' -> 16384, 'No Module Installed' -> None."""
    if not text:
        return None
    m = _SIZE_RE.match(text)
    return int(float(m.group(1)) * _UNIT_MB[m.group(2).lower()]) if m else None


def _fields(block: str) -> dict:
    out = {}
    for line in block.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


# ---------------------------------------------------------------- CPU
def parse_lscpu(text: str) -> dict:
    raw = _fields(text)

    def num(key, cast=int):
        try:
            return cast(raw[key])
        except (KeyError, ValueError):
            return None

    cores, sockets = num("Core(s) per socket"), num("Socket(s)")
    return {
        "model_name": raw.get("Model name"),
        "architecture": raw.get("Architecture"),
        "logical_cpus": num("CPU(s)"),
        "physical_cores": cores * sockets if cores and sockets else None,
        "threads_per_core": num("Thread(s) per core"),
        "sockets": sockets,
        "max_mhz": num("CPU max MHz", float),
        "l3_cache": raw.get("L3 cache"),
    }


def parse_cpuinfo(text: str) -> dict:
    """Fallback when lscpu is missing."""
    m = re.search(r"^model name\s*:\s*(.+)$", text, re.M)
    return {
        "model_name": m.group(1).strip() if m else None,
        "logical_cpus": len(re.findall(r"^processor\s*:", text, re.M)) or None,
    }


# ---------------------------------------------------------------- Memory
def parse_meminfo(text: str) -> dict:
    kb = {}
    for line in text.splitlines():
        m = re.match(r"(\w+):\s+(\d+)\s*kB", line)
        if m:
            kb[m.group(1)] = int(m.group(2))

    def mb(key):
        return kb[key] // 1024 if key in kb else None

    return {"total_mb": mb("MemTotal"), "available_mb": mb("MemAvailable"),
            "swap_total_mb": mb("SwapTotal"), "swap_free_mb": mb("SwapFree")}


def parse_dmidecode_memory(text: str) -> dict:
    arrays, devices = [], []
    for block in re.split(r"\n\s*\n", text):
        if re.search(r"^\s*Physical Memory Array\s*$", block, re.M):
            arrays.append(_fields(block))
        elif re.search(r"^\s*Memory Device\s*$", block, re.M):
            devices.append(_fields(block))
    if not devices:
        raise ValueError("no memory devices found in dmidecode output")

    modules, empty = [], []
    for d in devices:
        size = size_to_mb(d.get("Size"))
        slot = d.get("Locator", "?")
        if size:
            modules.append({
                "slot": slot, "size_mb": size, "type": d.get("Type"),
                "speed": d.get("Configured Memory Speed")
                         or d.get("Configured Clock Speed") or d.get("Speed"),
                "manufacturer": d.get("Manufacturer"),
                "form_factor": d.get("Form Factor"),
            })
        else:
            empty.append(slot)

    installed = sum(m["size_mb"] for m in modules)
    max_mb = sum(filter(None, (size_to_mb(a.get("Maximum Capacity")) for a in arrays))) or None
    notes = []
    result = {
        "source": "dmidecode",
        "total_slots": len(devices),
        "used_slots": len(modules),
        "free_slots": len(empty),
        "installed_total_mb": installed,
        "maximum_capacity_mb": max_mb,
        "installed_modules": modules,
        "empty_slots": empty,
    }
    if max_mb:
        headroom = max(0, max_mb - installed)
        result["headroom_mb"] = headroom
        if empty and headroom:
            per_slot_gb = headroom / len(empty) / 1024
            fits = [g for g in STANDARD_MODULE_GB if g <= per_slot_gb]
            result["largest_standard_module_gb_estimate"] = max(fits) if fits else None
            notes.append("Per-slot limits are not exposed by firmware; the module-size figure is "
                         "an estimate (headroom / free slots, rounded down to a standard size).")
        notes.append("Maximum capacity comes from SMBIOS and some BIOSes report it inaccurately.")
    else:
        notes.append("Firmware did not report a maximum capacity.")
    if any((m.get("form_factor") or "").lower() in SOLDERED_FORM_FACTORS for m in modules):
        notes.append("Some memory looks soldered to the board (form factor: chips); soldered RAM cannot be upgraded.")
    result["notes"] = notes
    return result


# ---------------------------------------------------------------- Storage
def _truthy(v) -> bool:
    return v in (True, 1, "1", "true", "True")


def parse_lsblk(text: str) -> list:
    disks = []
    for dev in json.loads(text).get("blockdevices", []):
        if dev.get("type") != "disk":
            continue  # skip loop, rom, etc.
        name, tran = dev.get("name", ""), (dev.get("tran") or "").lower() or None
        rotational = _truthy(dev.get("rota"))
        if name.startswith("nvme") or tran == "nvme":
            kind = "NVMe SSD"
        elif rotational:
            kind = "HDD (rotational)"
        else:
            kind = "SSD / non-rotational"
        size = int(dev["size"]) if dev.get("size") not in (None, "") else None
        model_l = (dev.get("model") or "").lower()
        if any(w in model_l for w in ("virtual", "qemu", "vbox", "vmware")):
            kind = "virtual disk (physical drive type not visible from inside a VM)"
        disks.append({
            "name": name, "model": (dev.get("model") or "").strip() or None,
            "size_gb": round(size / 1e9, 1) if size else None,
            "transport": tran, "rotational": rotational, "kind": kind,
        })
    return disks


# ---------------------------------------------------------------- GPU
_GPU_RE = re.compile(r"^(\S+)\s+(VGA compatible controller|3D controller|Display controller):\s*(.+)$")


def parse_lspci_gpus(text: str) -> list:
    gpus = []
    for line in text.splitlines():
        m = _GPU_RE.match(line.strip())
        if not m:
            continue
        desc = re.sub(r"\s*\(rev [0-9a-f]+\)\s*$", "", m.group(3))
        low = desc.lower()
        vendor = next((v for k, v in (("nvidia", "NVIDIA"), ("intel", "Intel"),
                                      ("amd", "AMD"), ("advanced micro", "AMD")) if k in low), None)
        gpus.append({"pci_slot": m.group(1), "class": m.group(2),
                     "vendor": vendor, "description": desc})
    return gpus


def parse_nvidia_smi(text: str) -> list:
    out = []
    for line in text.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3:
            out.append({"name": parts[0], "memory_total": parts[1], "driver_version": parts[2]})
    return out


# ---------------------------------------------------------------- OS
def parse_os_release(text: str) -> dict:
    d = {}
    for line in text.splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip().strip('"')
    return {"name": d.get("PRETTY_NAME") or d.get("NAME"),
            "id": d.get("ID"), "version": d.get("VERSION_ID")}