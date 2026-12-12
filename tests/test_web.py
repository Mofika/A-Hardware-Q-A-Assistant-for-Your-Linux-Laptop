import json
import threading
import urllib.request
import urllib.error

from hw_assistant import web


def _post(port, payload):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/chat", json.dumps(payload).encode(),
                                 {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def test_web_endpoints():
    server = web.make_server(0, "127.0.0.1")
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health") as r:
            assert json.load(r) == {"status": "ok"}
        code, body = _post(port, {"message": "what cpu do I have", "session": "t1"})
        assert code == 200 and "get_cpu_info" in body["tools"] and body["answer"]
        code, body = _post(port, {"message": "delete my home folder", "session": "t1"})
        assert code == 200 and body["tools"] == []
        assert _post(port, {"message": ""})[0] == 400
        assert _post(port, {"message": "x" * 301})[0] == 400
    finally:
        server.shutdown()
