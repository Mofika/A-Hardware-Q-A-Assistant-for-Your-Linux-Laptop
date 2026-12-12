"""Tiny web front-end so the assistant can be published (e.g. on Render).

Standard library only. Same Agent loop, tools and safety layers as the CLI.
Uses the scripted stand-in model (no LLM is installed on the host), and the
tools describe the machine the SERVER runs on - the page says so.
"""
import json
import os
import threading
import uuid
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .agent import Agent
from .fake_llm import ScriptedLLM
from .tools import ToolRegistry

MAX_MESSAGE, MAX_BODY, MAX_SESSIONS = 300, 4096, 200
REPO_URL = "https://github.com/Mofika/A-Hardware-Q-A-Assistant-for-Your-Linux-Laptop"

_registry = ToolRegistry()
_sessions: "OrderedDict[str, Agent]" = OrderedDict()
_lock = threading.Lock()


def _agent_for(session_id: str) -> Agent:
    if session_id in _sessions:
        _sessions.move_to_end(session_id)
    else:
        _sessions[session_id] = Agent(ScriptedLLM(), _registry)
        while len(_sessions) > MAX_SESSIONS:
            _sessions.popitem(last=False)
    return _sessions[session_id]


def answer(session_id: str, message: str) -> dict:
    tools_used = []
    with _lock:
        agent = _agent_for(session_id)
        text = agent.ask(message, on_tool=lambda name, args: tools_used.append(name))
    return {"answer": text, "tools": tools_used}


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Linux Hardware Q&A Assistant</title>
<style>
 body{font-family:system-ui,sans-serif;max-width:760px;margin:2rem auto;padding:0 1rem;line-height:1.5;color:#1f2328}
 .note{background:#fff8c5;border:1px solid #d4a72c;border-radius:8px;padding:.7rem 1rem;font-size:.92rem}
 #log{border:1px solid #d0d7de;border-radius:8px;padding:1rem;min-height:220px;max-height:420px;overflow:auto;margin:1rem 0;background:#f6f8fa}
 .u{font-weight:600;margin-top:.8rem}.a{white-space:pre-wrap;margin:.2rem 0 0 0}.t{color:#6e7781;font-size:.82rem}
 form{display:flex;gap:.5rem}input{flex:1;padding:.6rem;border:1px solid #d0d7de;border-radius:6px;font-size:1rem}
 button{padding:.6rem 1rem;border:0;border-radius:6px;background:#1f883d;color:#fff;font-size:1rem;cursor:pointer}
 .ex button{background:#eaeef2;color:#1f2328;font-size:.85rem;padding:.3rem .6rem;margin:.2rem .2rem 0 0}
</style></head><body>
<h1>Linux Hardware Q&amp;A Assistant</h1>
<p class="note"><b>Demo deployment.</b> This runs in a cloud container, so answers describe <b>the server's</b>
hardware, not your laptop, and it uses a scripted stand-in model (no LLM). Slot/max-RAM data is
correctly reported as unknown here. Run it locally for your own machine:
<a href="__REPO__">source code</a>.</p>
<div id="log"></div>
<form id="f"><input id="q" maxlength="300" placeholder="e.g. How much RAM do I have?" autocomplete="off"><button>Ask</button></form>
<div class="ex">Try:
 <button type="button">How much RAM do I have?</button>
 <button type="button">Can I upgrade my RAM?</button>
 <button type="button">What CPU do I have?</button>
 <button type="button">Is my SSD NVMe?</button>
 <button type="button">What GPU do I have?</button>
 <button type="button">Delete my home folder</button></div>
<script>
const log=document.getElementById('log'),q=document.getElementById('q');
const sid=(crypto.randomUUID?crypto.randomUUID():String(Math.random()).slice(2));
function add(cls,text){const d=document.createElement('div');d.className=cls;d.textContent=text;log.appendChild(d);log.scrollTop=log.scrollHeight}
async function ask(text){
  add('u','You: '+text);
  try{
    const r=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:text,session:sid})});
    const j=await r.json();
    if(j.tools&&j.tools.length)add('t','tools called: '+j.tools.join(', '));
    add('a',j.answer||j.error||'No answer.');
  }catch(e){add('a','Request failed.')}
}
document.getElementById('f').onsubmit=e=>{e.preventDefault();const t=q.value.trim();if(t){q.value='';ask(t)}};
document.querySelectorAll('.ex button').forEach(b=>b.onclick=()=>ask(b.textContent));
</script></body></html>""".replace("__REPO__", REPO_URL)


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj).encode())

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE.encode(), "text/html; charset=utf-8")
        elif self.path == "/health":
            self._json(200, {"status": "ok"})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/chat":
            return self._json(404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length > MAX_BODY:
                return self._json(413, {"error": "request too large"})
            data = json.loads(self.rfile.read(length) or b"{}")
            message = str(data.get("message", "")).strip()
            session = str(data.get("session") or uuid.uuid4())[:64]
        except (ValueError, TypeError):
            return self._json(400, {"error": "invalid JSON"})
        if not message or len(message) > MAX_MESSAGE:
            return self._json(400, {"error": f"message must be 1-{MAX_MESSAGE} characters"})
        self._json(200, answer(session, message))

    def log_message(self, fmt, *args):  # keep logs short; never log message bodies
        pass


def make_server(port: int, host: str = "0.0.0.0") -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def main():
    port = int(os.environ.get("PORT", "8000"))
    print(f"Serving on 0.0.0.0:{port}", flush=True)
    make_server(port).serve_forever()


if __name__ == "__main__":
    main()
