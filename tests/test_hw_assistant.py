import json
import pytest

from hw_assistant import parsers, tools
from hw_assistant.executor import CommandError, run_allowed
from hw_assistant.tools import ToolRegistry

DMI = """# dmidecode 3.4
Handle 0x0010, DMI type 16, 23 bytes
Physical Memory Array
\tLocation: System Board Or Motherboard
\tUse: System Memory
\tMaximum Capacity: 64 GB
\tNumber Of Devices: 2

Handle 0x0011, DMI type 17, 92 bytes
Memory Device
\tSize: 16 GB
\tForm Factor: SODIMM
\tLocator: DIMM A
\tType: DDR4
\tSpeed: 3200 MT/s
\tManufacturer: Samsung
\tConfigured Memory Speed: 3200 MT/s

Handle 0x0012, DMI type 17, 92 bytes
Memory Device
\tSize: No Module Installed
\tForm Factor: SODIMM
\tLocator: DIMM B
"""

LSBLK = json.dumps({"blockdevices": [
    {"name": "nvme0n1", "size": 512110190592, "type": "disk", "model": "WDC PC SN730 ", "rota": False, "tran": "nvme"},
    {"name": "sda", "size": "1000204886016", "type": "disk", "model": "ST1000", "rota": "1", "tran": "sata"},
    {"name": "loop0", "size": 1000, "type": "loop", "model": None, "rota": False, "tran": None},
]})


def test_dmidecode_example_from_assignment():
    d = parsers.parse_dmidecode_memory(DMI)
    assert d["installed_total_mb"] == 16 * 1024
    assert (d["total_slots"], d["used_slots"], d["free_slots"]) == (2, 1, 1)
    assert d["maximum_capacity_mb"] == 64 * 1024
    assert d["largest_standard_module_gb_estimate"] == 32   # 48 GB headroom -> 32 GB stick


def test_dmidecode_garbage_raises():
    with pytest.raises(ValueError):
        parsers.parse_dmidecode_memory("# No SMBIOS nor DMI entry point found")


def test_lsblk_classification_handles_both_rota_styles():
    disks = {d["name"]: d for d in parsers.parse_lsblk(LSBLK)}
    assert set(disks) == {"nvme0n1", "sda"}            # loop device filtered
    assert disks["nvme0n1"]["kind"] == "NVMe SSD"
    assert disks["sda"]["kind"].startswith("HDD")


def test_lspci_gpu():
    txt = ("00:02.0 VGA compatible controller: Intel Corporation UHD Graphics 620 (rev 07)\n"
           "01:00.0 3D controller: NVIDIA Corporation GP108M [GeForce MX150] (rev a1)\n"
           "00:1f.3 Audio device: Intel Corporation Sunrise Point-LP HD Audio")
    g = parsers.parse_lspci_gpus(txt)
    assert [x["vendor"] for x in g] == ["Intel", "NVIDIA"]


def test_size_parser():
    assert parsers.size_to_mb("8192 MB") == 8192
    assert parsers.size_to_mb("No Module Installed") is None


# ---------------------------- safety
def test_executor_rejects_non_allowlisted_commands():
    for name, args in [("bash", ["-c", "id"]), ("dmidecode", ["-t", "memory;rm -rf /"]),
                       ("lsblk", ["--help"]), ("rm", ["-rf", "/"])]:
        with pytest.raises(CommandError) as e:
            run_allowed(name, args)
        assert e.value.kind == "not_allowed"


def test_registry_rejects_unknown_tool_and_bad_args():
    reg = ToolRegistry()
    assert "error" in reg.call("run_command", {"cmd": "rm -rf /"})
    assert "error" in reg.call("get_memory_slots", {"evil": True})
    assert "error" in reg.call("get_memory_slots", {"include_empty_slots": "banana"})


def test_memory_slots_falls_back_without_root(monkeypatch):
    def boom(*a, **k):
        raise CommandError("permission_denied", "sudo: a password is required")
    monkeypatch.setattr(tools, "run_allowed", boom)
    r = tools.get_memory_slots()
    assert r["limited"] is True and "UNKNOWN" in r["notes"][0]
    assert "maximum_capacity_mb" not in r                # must not invent a number


def test_registry_never_raises(monkeypatch):
    monkeypatch.setattr(tools, "get_battery", lambda: 1 / 0)
    reg = ToolRegistry()
    reg._tools["get_battery"].func = lambda: 1 / 0
    assert "ZeroDivisionError" in reg.call("get_battery")["error"]


def test_offline_answer_matches_assignment_example():
    from hw_assistant.offline import render
    r = parsers.parse_dmidecode_memory(DMI)
    text = render("get_memory_slots", r)
    assert "16 GB in 1 of 2 slots" in text and "up to 64 GB" in text and "32 GB" in text


def test_offline_limited_memory_does_not_invent_numbers():
    from hw_assistant.offline import render
    text = render("get_memory_slots", {"limited": True, "total_mb": 3858, "notes": []})
    assert "cannot determine" in text and "64" not in text
