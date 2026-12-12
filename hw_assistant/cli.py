import argparse
import os
import sys

from .agent import Agent
from .fake_llm import ScriptedLLM
from .llm import LLMUnavailable, OllamaClient
from .offline import OfflineRouter
from .tools import ToolRegistry

HELP = "Commands: /tools  list tools | /reset  clear conversation | /quit"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="hw_assistant", description="Local Linux hardware Q&A assistant")
    ap.add_argument("--model", default=os.environ.get("HW_MODEL", "qwen2.5:7b"))
    ap.add_argument("--host", default=os.environ.get("OLLAMA_HOST", "http://localhost:11434"))
    ap.add_argument("--no-llm", action="store_true", help="keyword router, prints raw structured data")
    ap.add_argument("--demo-model", action="store_true",
                    help="run the real Agent loop with a scripted fake model")
    ap.add_argument("--raw", action="store_true", help="with --no-llm: print raw JSON instead of sentences")
    ap.add_argument("--list-tools", action="store_true")
    ap.add_argument("--quiet", action="store_true", help="hide the tool-call trace")
    args = ap.parse_args(argv)

    registry = ToolRegistry()
    if args.list_tools:
        print(registry.describe())
        return 0

    if args.no_llm:
        bot = OfflineRouter(registry, raw=args.raw)
    elif args.demo_model:
        bot = Agent(ScriptedLLM(), registry)
    else:
        host = args.host if args.host.startswith("http") else f"http://{args.host}"
        llm = OllamaClient(args.model, host)
        try:
            llm.check()
        except LLMUnavailable as e:
            print(f"error: {e}\nTip: run with --no-llm to test the tools without a model.", file=sys.stderr)
            return 1
        bot = Agent(llm, registry)

    def trace(name, a):
        if not args.quiet:
            print(f"  -> tool: {name}({a or ''})", file=sys.stderr)

    print(f"Hardware assistant ready (model: {'none' if args.no_llm else 'scripted demo' if args.demo_model else args.model}). {HELP}")
    while True:
        try:
            q = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not q:
            continue
        if q in ("/quit", "/exit"):
            return 0
        if q == "/tools":
            print(registry.describe())
            continue
        if q == "/reset":
            bot.reset()
            print("conversation cleared.")
            continue
        try:
            print(f"\nassistant> {bot.ask(q, on_tool=trace)}")
        except LLMUnavailable as e:
            print(f"error: {e}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
