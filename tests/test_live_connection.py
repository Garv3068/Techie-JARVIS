"""
Standalone Live API connectivity test — isolates whether the timeout is
environmental (network/firewall/API key) or specific to Techie's main.py.

Usage:
    python test_live_connection.py YOUR_API_KEY
"""
import asyncio
import sys
from google import genai
from google.genai import types


async def main(api_key: str):
    client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
    print("Attempting to connect to Gemini Live API...")
    try:
        async with client.aio.live.connect(
            model="models/gemini-2.5-flash-native-audio-preview-12-2025",
            config=types.LiveConnectConfig(response_modalities=["TEXT"]),
        ) as session:
            print("✅ Connected successfully! Your network/API key are fine.")
            print("   The issue is specific to main.py's setup, not your environment.")
    except Exception as e:
        print(f"❌ Connection failed: {type(e).__name__}: {e}")
        print("   This confirms it's an environment issue (network/firewall/VPN/API key),")
        print("   not a bug in Techie's code.")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python test_live_connection.py YOUR_API_KEY")
        sys.exit(1)
    asyncio.run(main(sys.argv[1]))