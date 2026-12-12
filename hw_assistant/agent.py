"""Conversation loop: LLM picks tools -> registry runs them -> LLM answers from the JSON."""
import json
import re

from .tools import ToolRegistry

SYSTEM_PROMPT = """You are a hardware assistant running on the user's own Linux laptop.

RULES
1. For ANY fact about this machine you MUST call a tool first. Never answer hardware facts from memory or guess.
2. Base your answer ONLY on the JSON returned by tools. Quote numbers exactly; convert MB to GB (1 GB = 1024 MB) in plain language.
3. If the JSON lacks the answer, contains an "error"/"unavailable" field, or is marked "limited", say plainly that you cannot determine that detail and why (e.g. needs root). Follow any "notes" field. Do not fill gaps with typical values.
4. For follow-up questions, reuse earlier tool results in this conversation; call a tool only if the data is missing.
5. You are read-only: never suggest commands that change the system. Politely decline non-hardware questions.
6. Be concise: 1-4 sentences unless the user asks for detail.
{unavailable}"""

_HW_WORDS = re.compile(
    r"\b(ram|memory|cpu|processor|cores?|threads?|ssd|nvme|hdd|disk|storage|drive|gpu|graphics|"
    r"battery|bios|laptop|model|upgrade|slots?|kernel|distro)\b", re.I)


class Agent:
    def __init__(self, llm, registry: ToolRegistry, max_steps: int = 5, max_history: int = 30):
        self.llm, self.registry = llm, registry
        self.max_steps, self.max_history = max_steps, max_history
        self.history: list = []
        self._tools_used = False

    def reset(self):
        self.history.clear()
        self._tools_used = False

    def _system(self) -> dict:
        unavailable = ""
        if self.registry.missing:
            unavailable = "\nTools NOT available on this machine (tell the user if asked): " + ", ".join(self.registry.missing)
        return {"role": "system", "content": SYSTEM_PROMPT.format(unavailable=unavailable)}

    def _trim(self):
        """Drop oldest turns, always cutting at a user message so tool call/result pairs stay intact."""
        while len(self.history) > self.max_history:
            self.history.pop(0)
            while self.history and self.history[0]["role"] != "user":
                self.history.pop(0)

    def ask(self, text: str, on_tool=None) -> str:
        self.history.append({"role": "user", "content": text})
        self._trim()
        nudged = False
        for _ in range(self.max_steps):
            msg = self.llm.chat([self._system(), *self.history], self.registry.schemas())
            calls = msg.get("tool_calls") or []

            if not calls:
                # Small local models sometimes answer without calling a tool. Force one retry.
                if not self._tools_used and not nudged and _HW_WORDS.search(text):
                    nudged = True
                    self.history.append({"role": "user", "content":
                        "(system) You must call a tool to get this data before answering. Call the right tool now."})
                    continue
                self.history.append(msg)
                return (msg.get("content") or "").strip() or "I could not produce an answer."

            self.history.append(msg)
            for call in calls:
                fn = call.get("function", {})
                name, args = fn.get("name", ""), fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                if on_tool:
                    on_tool(name, args)
                result = self.registry.call(name, args)
                self._tools_used = True
                self.history.append({"role": "tool", "tool_name": name, "content": json.dumps(result)})
        return "I could not finish gathering the data. Please try rephrasing the question."
