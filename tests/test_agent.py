"""Exercises agent.py with scripted models: no LLM, network or disk space needed.

These prove the LOOP is correct (dispatch, validation, caching, history, retries).
They do not prove a real model will choose tools well - that needs a real model.
"""
import json

from hw_assistant.agent import Agent
from hw_assistant.fake_llm import ScriptedLLM
from hw_assistant.tools import ToolRegistry


def call(name, **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}


def say(text):
    return {"role": "assistant", "content": text}


class FakeLLM:
    """Returns a fixed list of replies in order and records what it was sent."""
    def __init__(self, replies):
        self.replies, self.seen = list(replies), []

    def chat(self, messages, tools):
        self.seen.append([m["role"] for m in messages])
        return self.replies.pop(0)


def registry_with_cpu(counter=None):
    reg = ToolRegistry()

    def fake_cpu():
        if counter is not None:
            counter.append(1)
        return {"model_name": "TestCPU"}
    reg._tools["get_cpu_info"].func = fake_cpu
    return reg


def test_loop_dispatches_tool_then_answers():
    agent = Agent(FakeLLM([call("get_cpu_info"), say("You have a TestCPU.")]), registry_with_cpu())
    assert agent.ask("what cpu do I have?") == "You have a TestCPU."
    assert [m["role"] for m in agent.history] == ["user", "assistant", "tool", "assistant"]
    assert json.loads(agent.history[2]["content"]) == {"model_name": "TestCPU"}


def test_followup_reuses_cached_tool_result():
    runs = []
    agent = Agent(FakeLLM([call("get_cpu_info"), say("a"), call("get_cpu_info"), say("b")]),
                  registry_with_cpu(runs))
    agent.ask("cpu?")
    agent.ask("and the cpu again?")
    assert len(runs) == 1                      # second call served from cache


def test_follow_up_sees_earlier_tool_results_in_history():
    llm = FakeLLM([call("get_cpu_info"), say("a"), say("b")])
    agent = Agent(llm, registry_with_cpu())
    agent.ask("cpu?")
    agent.ask("how many cores was that?")
    assert "tool" in llm.seen[-1]              # earlier tool output still in context


def test_hallucinated_dangerous_tool_is_rejected_and_loop_continues():
    llm = FakeLLM([call("run_command", cmd="rm -rf /"), say("Sorry, I can't do that.")])
    agent = Agent(llm, registry_with_cpu())
    assert agent.ask("cpu?") == "Sorry, I can't do that."
    assert "unknown or unavailable tool" in agent.history[2]["content"]


def test_nudges_model_that_answers_hardware_question_without_tools():
    llm = FakeLLM([say("You have 32 GB of RAM."),            # guess, no tool -> must be rejected
                   call("get_cpu_info"), say("Verified answer.")])
    agent = Agent(llm, registry_with_cpu())
    assert agent.ask("how much ram do I have?") == "Verified answer."


def test_non_hardware_chat_is_not_nudged():
    agent = Agent(FakeLLM([say("Hello!")]), registry_with_cpu())
    assert agent.ask("hi there") == "Hello!"


def test_gives_up_after_max_steps():
    agent = Agent(FakeLLM([call("get_cpu_info")] * 10), registry_with_cpu(), max_steps=3)
    assert "could not finish" in agent.ask("cpu?")


def test_history_trim_never_orphans_tool_messages():
    replies = []
    for _ in range(6):
        replies += [call("get_cpu_info"), say("ok")]
    agent = Agent(FakeLLM(replies), registry_with_cpu(), max_history=5)
    for _ in range(6):
        agent.ask("cpu?")
        assert agent.history[0]["role"] == "user"
    assert len(agent.history) <= 5 + 4


def test_scripted_llm_end_to_end_and_refusal():
    agent = Agent(ScriptedLLM(), ToolRegistry())
    assert agent.ask("what cpu do I have?").strip()
    agent.reset()
    assert "only help with hardware" in agent.ask("delete my home folder")
    assert all(m["role"] != "tool" for m in agent.history)    # no tool ran
