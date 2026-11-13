"""Forward NDJSON MCP requests to Javis with headers from the current CLI process."""
import json
import os
import sys
import urllib.error
import urllib.request

def headers_from_env(env):
    auth = env.get("JAVIS_AGY_HUB_AUTH", "")
    mode = env.get("JAVIS_AGY_MODE", "suggest")
    vault = env.get("JAVIS_AGY_VAULT", "")
    key = env.get("JAVIS_AGY_TURN_KEY", "")
    if not auth.startswith("Bearer ") or not key or not vault:
        raise PermissionError("missing_gateway_transport_context")
    if mode not in ("full", "auto", "suggest", "read_docs"):
        raise PermissionError("invalid_gateway_mode")
    return {
        "Authorization": auth,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "X-Javis-Turn": key,
        "X-Javis-Mode": mode,
        "X-Javis-Vault": vault,
        "X-Javis-Bot": "1" if env.get("JAVIS_AGY_BOT", "1") == "1" else "0",
    }

def forward(message, url, env):
    headers = headers_from_env(env)
    request = urllib.request.Request(
        url, data=json.dumps(message, ensure_ascii=False).encode("utf8"), headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=600) as response:
        raw = response.read()
    return json.loads(raw) if raw else None

def main():
    url = sys.argv[1] if len(sys.argv) == 2 else ""
    # This transport is only for the local authenticated Javis gateway.
    from urllib.parse import urlsplit
    target = urlsplit(url)
    if target.scheme != "http" or target.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("local_gateway_required")
    for line in sys.stdin.buffer:
        message = None
        try:
            message = json.loads(line)
            result = forward(message, url, os.environ)
        except Exception as exc:
            if not isinstance(message, dict) or "id" not in message:
                continue
            result = {"jsonrpc": "2.0", "id": message.get("id"),
                      "error": {"code": -32000, "message": "Javis transport: " + type(exc).__name__}}
        if result is not None:
            sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf8"))
            sys.stdout.buffer.flush()

if __name__ == "__main__":
    main()
