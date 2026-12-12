"""Thin client for a LOCAL Ollama server (nothing leaves the machine)."""
import requests


class LLMUnavailable(RuntimeError):
    pass


class OllamaClient:
    def __init__(self, model: str = "qwen2.5:7b", host: str = "http://localhost:11434", timeout: int = 180):
        self.model, self.host, self.timeout = model, host.rstrip("/"), timeout

    def check(self) -> None:
        try:
            r = requests.get(f"{self.host}/api/tags", timeout=5)
            r.raise_for_status()
        except requests.RequestException as e:
            raise LLMUnavailable(f"Cannot reach Ollama at {self.host} ({e}). Start it with: ollama serve") from e
        names = {m["name"] for m in r.json().get("models", [])}
        if self.model not in names and f"{self.model}:latest" not in names:
            raise LLMUnavailable(f"Model '{self.model}' is not installed. Run: ollama pull {self.model}")

    def chat(self, messages: list, tools: list) -> dict:
        payload = {"model": self.model, "messages": messages, "tools": tools,
                   "stream": False, "options": {"temperature": 0}}
        try:
            r = requests.post(f"{self.host}/api/chat", json=payload, timeout=self.timeout)
            r.raise_for_status()
        except requests.RequestException as e:
            raise LLMUnavailable(f"Ollama request failed: {e}") from e
        return r.json()["message"]
