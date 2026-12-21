"""
Tests plain (non-Live) Gemini API access — no WebSocket involved at all.
If this works but test_live_connection.py doesn't, the issue is specific
to the Live API / WebSocket endpoint (region gating, proxy blocking
WebSocket upgrades, etc.) rather than your key, network, or Google access
in general.

Usage:
    python test_plain_api.py YOUR_API_KEY
"""
import sys
from google import genai


def main(api_key: str):
    client = genai.Client(api_key=api_key)
    print("Attempting a plain (non-streaming) Gemini API call...")
    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents="Say hello in one short sentence.",
        )
        print("✅ Plain API call succeeded:")
        print("  ", response.text.strip())
        print()
        print("This means your key + network + Google API access all work fine.")
        print("The problem is specific to the Live API / WebSocket endpoint.")
    except Exception as e:
        print(f"❌ Plain API call also failed: {type(e).__name__}: {e}")
        print("This points to a broader issue: bad key, network block, or")
        print("Gemini API not accessible from your network/region at all.")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python test_plain_api.py YOUR_API_KEY")
        sys.exit(1)
    main(sys.argv[1])