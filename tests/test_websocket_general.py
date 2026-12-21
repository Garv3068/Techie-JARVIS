"""
Tests whether WebSockets work AT ALL on this network/machine, using a
public echo server that has nothing to do with Google. This isolates:

  - If this FAILS too -> something on your machine/network blocks WebSocket
    upgrades in general (antivirus web-shield, corporate/ISP DPI, a proxy
    env var). Not a Google-specific or Techie-specific problem.

  - If this SUCCEEDS -> WebSockets work fine in general, and something is
    specifically interfering with Google's Live API endpoint/domain
    (e.g. a security product doing per-domain TLS inspection, or the
    Live API being gated for your account/region even though the plain
    REST API isn't).

Usage:
    python test_websocket_general.py
"""
import asyncio


async def main():
    print("Checking installed proxy environment variables...")
    import os
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
        val = os.environ.get(var)
        if val:
            print(f"  ⚠️  {var} = {val}  (this can interfere with WebSocket libraries)")
    print()

    print("Attempting a WebSocket connection to a public echo server (wss://echo.websocket.org)...")
    try:
        import websockets
        async with websockets.connect("wss://echo.websocket.org", open_timeout=10) as ws:
            await ws.send("ping")
            reply = await asyncio.wait_for(ws.recv(), timeout=10)
            print(f"✅ WebSocket connected and echoed back: {reply!r}")
            print()
            print("WebSockets work fine in general on this network.")
            print("=> The problem is specific to Google's Live API domain/endpoint,")
            print("   not WebSockets as a protocol. Try: a different network (phone")
            print("   hotspot), disabling any VPN, or fully disabling antivirus")
            print("   'web protection' / HTTPS scanning temporarily and retrying.")
    except Exception as e:
        print(f"❌ WebSocket connection failed: {type(e).__name__}: {e}")
        print()
        print("WebSockets are being blocked/interfered with on this network in")
        print("general (not just for Google). Likely causes, in order of odds:")
        print("  1. Antivirus 'web shield' / HTTPS inspection (try disabling temporarily)")
        print("  2. A VPN client")
        print("  3. Corporate/school/ISP-level filtering (try a phone hotspot)")


if __name__ == "__main__":
    asyncio.run(main())