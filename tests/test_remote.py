# SPDX-License-Identifier: GPL-3.0-or-later

import json
import urllib.error
import urllib.request

from hub import remote


def ask(address, path, headers=None, method="GET"):
    request = urllib.request.Request(f"{address}/{path}", headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=5) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_requests_from_web_pages_are_refused():
    assert remote.allowed({"Host": "127.0.0.1:47822"}) and remote.allowed({"Host": "localhost:47822"})
    assert remote.allowed({"Host": "127.0.0.1:47822", "Sec-Fetch-Site": "none"})  # address typed in a browser
    assert not remote.allowed({"Host": "127.0.0.1:47822", "Origin": "https://evil.example"})
    assert not remote.allowed({"Host": "127.0.0.1:47822", "Sec-Fetch-Site": "cross-site"})
    assert not remote.allowed({"Host": "evil.example:47822"}) and not remote.allowed({})


def test_server_runs_commands_and_stops():
    seen = []

    def handle(parts):
        seen.append(parts)
        if parts == ["boom"]:
            raise RuntimeError("secret detail")
        return (200, {"ok": True, "parts": parts}) if parts[:1] != ["missing"] else (404, {"ok": False})
    server = remote.Remote(handle)
    server.configure(False, 0)
    assert server.server is None and server.address() == "" and server.error == ""
    server.configure(True, 0)  # port 0: any free port
    address = server.address()
    assert address.startswith("http://127.0.0.1:") and server.server.server_address[0] == "127.0.0.1"
    try:
        assert ask(address, "screen/clock%20one?x=1") == (200, {"ok": True, "parts": ["screen", "clock one"]})
        assert ask(address, "action/pomodoro/toggle", method="POST")[1]["parts"] == ["action", "pomodoro", "toggle"]
        assert ask(address, "")[1]["parts"] == [] and ask(address, "missing")[0] == 404
        status, body = ask(address, "boom")
        assert status == 500 and "secret" not in json.dumps(body)
        count = len(seen)
        assert ask(address, "next", headers={"Origin": "https://evil.example"})[0] == 403
        assert ask(address, "next", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert len(seen) == count  # refused requests never reach the hub

        busy = remote.Remote(handle)
        busy.configure(True, server.port)
        assert busy.server is None and "in use" in busy.error
    finally:
        server.configure(False, 0)
    assert server.server is None
