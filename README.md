# Local Linux Hardware Q&A Assistant

Chat in plain English about *this* laptop's hardware. The LLM never guesses and never runs shell:
it picks a **tool name**, Python runs a fixed read-only command, a parser turns the output into JSON,
and the LLM answers only from that JSON.

```
question -> LLM picks tool -> registry validates -> allow-listed exec (shell=False) -> parser -> JSON -> LLM answer
```

## Setup (5 steps)
```bash
# 1. Python 3.10+ and dependencies
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. System tools (Debian/Ubuntu names; Fedora: util-linux pciutils dmidecode)
sudo apt install util-linux pciutils dmidecode

# 3. Local model (fully offline after the pull)
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:7b          # smaller machine: ollama pull llama3.2:3b  (then --model llama3.2:3b)

# 4. Let dmidecode run as root for ONE exact command only
./scripts/install_sudoers.sh

# 5. Run
python -m hw_assistant
```
Test without any model: `python -m hw_assistant --no-llm`.  Unit tests: `pytest -q`.

## Try these
- How much RAM do I have?
- Can I add more RAM, and how much?   (then) *and what about the GPU?*
- Is my SSD NVMe?
- What is my battery health?
- What's my CPU's max clock?  /  Can I overclock it? (should refuse/say unknown)

## Layout
| File | Role |
|---|---|
| `executor.py` | allow-list of full command lines, `shell=False`, timeout, `sudo -n` only for dmidecode |
| `parsers.py` | pure text/JSON -> normalised dict functions (unit-tested) |
| `tools.py` | tool definitions + JSON schemas, arg validation, cache, availability discovery, fallbacks |
| `llm.py` | local Ollama client |
| `agent.py` | system prompt, tool-call loop, history trimming, "must call a tool" retry |
| `offline.py` | `--no-llm` keyword router |
| `cli.py` | chat REPL (`/tools`, `/reset`, `/quit`) |

## Design answers (for the interview)
- **Safety:** LLM can only name a tool; args are schema-validated; each command's exact argv is allow-listed; no shell; timeouts; read-only commands.
- **Permissions:** app runs as a normal user. Only `dmidecode -t memory` is elevated through a sudoers rule that pins the binary *and* arguments. If it is missing -> fallback to `/proc/meminfo` and the answer says slots/max RAM are unknown.
- **Accuracy:** strict system prompt, `limited`/`notes`/`error` fields in tool JSON, temperature 0, retry if the model answers without calling a tool, deterministic maths (headroom, module-size estimate) done in Python not by the LLM.
- **Portability:** `find_binary` at startup (incl. sbin dirs); missing tools are not offered to the model and are listed in the prompt; `lsblk` rota as bool or string; fallbacks lscpu->/proc/cpuinfo.
- **Follow-ups:** conversation history keeps tool results; a registry cache (static hardware forever, battery/memory a few seconds) avoids re-running commands.
- **Privacy:** local model through Ollama on localhost; hostname/serials are never collected.

## Troubleshooting
- Slots show "UNKNOWN": run `sudo -n /usr/sbin/dmidecode -t memory` - if it asks for a password, re-run step 4.
- VMs / some ARM laptops return no SMBIOS memory data: expected, the assistant should say it can't tell.
- Model ignores tools: use `qwen2.5:7b` or larger; very small models are weak at tool calling.

## Ideas to extend
Network/Wi-Fi (`lspci`, `/sys/class/net`), `jc` for more parsers, voice/TUI (Textual), an eval set of 30 questions with expected tool calls, OpenAI-compatible backend for cloud fallback.

## Run modes and status
| Mode | Command | What runs |
|---|---|---|
| Real LLM | `python -m hw_assistant --model qwen2.5:7b` | `agent.py` loop with a local Ollama model |
| Scripted demo | `python -m hw_assistant --demo-model` | same `agent.py` loop, keyword-based stand-in "model" |
| Rule-based | `python -m hw_assistant --no-llm` | keyword router, no agent loop |

Tests (`pytest -q`) cover parsers, safety checks, fallbacks and the agent loop with scripted models.
Not yet verified: behaviour with a real LLM (no model was installed on the dev machine).
Tested inside WSL2, where slot/max-RAM and disk type are correctly reported as undeterminable.
