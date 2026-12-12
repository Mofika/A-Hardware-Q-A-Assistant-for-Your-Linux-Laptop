"""A SCRIPTED stand-in for an LLM, used to exercise agent.py without any model.

It is NOT intelligent: it routes by keywords and writes the answer with the
same templates as offline mode. Its only job is to speak the same
chat(messages, tools) -> assistant-message protocol as OllamaClient, so the
real Agent loop (tool dispatch, validation, caching, history) runs end to end.
"""
import json
import re

from .offline import ROUTES, render


class ScriptedLLM:
    def chat(self, messages: list, tools: list) -> dict:
        if messages[-1]["role"] == "tool":
            i = len(messages) - 1
            results = []
            while messages[i]["role"] == "tool":
                results.append(messages[i])
                i -= 1
            text = "\n".join(render(m["tool_name"], json.loads(m["content"])) for m in reversed(results))
            return {"role": "assistant", "content": text}

        question = messages[-1]["content"]
        names = []
        for pattern, tool_names in ROUTES:
            if re.search(pattern, question, re.I):
                names += [t for t in tool_names if t not in names]
        if not names:
            return {"role": "assistant",
                    "content": "I can only help with hardware questions about this laptop."}
        return {"role": "assistant", "content": "",
                "tool_calls": [{"function": {"name": n, "arguments": {}}} for n in names]}
