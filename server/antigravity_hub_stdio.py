"""Forward NDJSON MCP requests to Javis with headers from the current CLI process."""
import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import quote

def headers_from_env(env, *, require_turn: bool = False) -> dict:
    """Build hub request headers from process env, falling back to config defaults only when unset."""
    auth = (env.get("JAVIS_AGY_HUB_AUTH") or env.get("JAVIS_AGY_DEFAULT_HUB_AUTH") or "").strip()
    mode = (env.get("JAVIS_AGY_MODE") or env.get("JAVIS_AGY_DEFAULT_MODE") or "suggest").strip().lower()
    vault = (env.get("JAVIS_AGY_VAULT") or env.get("JAVIS_AGY_DEFAULT_VAULT") or "").strip()
    key = (env.get("JAVIS_AGY_TURN_KEY") or "").strip()
    bot = (env.get("JAVIS_AGY_BOT") or env.get("JAVIS_AGY_DEFAULT_BOT") or "0").strip()
    if not auth.startswith("Bearer ") or (require_turn and (not key or not vault)):
        raise PermissionError("missing_gateway_transport_context")
    if mode not in ("full", "auto", "suggest", "read_docs"):
        raise PermissionError("invalid_gateway_mode")
    headers = {
        "Authorization": auth,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "X-Javis-Mode": mode,
        "X-Javis-Bot": "1" if bot == "1" else "0",
    }
    if vault:
        # Header values must be latin-1; a Vietnamese brain path ("Học phí Sunny") broke every request
        # with UnicodeEncodeError. Percent-encode like mcp_hub.ma_hoa_vault; resolve_vault decodes it.
        headers["X-Javis-Vault"] = vault if vault.isascii() else quote(vault, safe="/:\\ ")
    if key:
        headers["X-Javis-Turn"] = key
    return headers


def forward(message, url, env):
    """Forward one JSON-RPC payload to the local Javis MCP hub without using system HTTP proxies."""
    headers = headers_from_env(env)
    request = urllib.request.Request(
        url, data=json.dumps(message, ensure_ascii=False).encode("utf8"), headers=headers, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=600) as response:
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
        if not line.strip():
            continue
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
