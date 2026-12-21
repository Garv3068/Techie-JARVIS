"""
Round 2: finds which part of Techie's REAL live-session config makes the
server drop the connection (1008 Requested entity was not found) during a
"draw a cube" request.

Run from the project folder:   python diagnose_live.py
Uses the key from config/api_keys.json and never prints it.

Each test sends "draw a cube", answers the tool call exactly like Techie does,
then waits for Gemini to finish speaking its reply.
"""
import asyncio
import sys

from google import genai
from google.genai import types

import main as techie

FAKE_RESULT = ("Drew cube1 (cube): width 213px, height 213px, depth 213px, at 50%,50%, "
               "rotation x-25 y35 z0, colour #00e5ff. Screen is 1920x1080px.")


async def full_round_trip(session):
    """Returns a short status string; raises on server error."""
    await session.send_client_content(
        turns={"role": "user", "parts": [{"text": "Draw a cube on the screen."}]},
        turn_complete=True)
    called = False
    while True:
        async for r in session.receive():
            if r.tool_call:
                called = True
                frs = [types.FunctionResponse(id=fc.id, name=fc.name, response={"result": FAKE_RESULT})
                       for fc in r.tool_call.function_calls]
                await session.send_tool_response(function_responses=frs)
            if r.server_content and r.server_content.turn_complete:
                return "tool call + reply completed" if called else "answered without calling the tool"


async def attempt(client, label, cfg):
    try:
        async with client.aio.live.connect(model=techie.LIVE_MODEL, config=cfg) as s:
            msg = await asyncio.wait_for(full_round_trip(s), timeout=40)
        print(f"  OK    {label}: {msg}")
        return True
    except asyncio.TimeoutError:
        print(f"  ??    {label}: timed out waiting for a reply")
    except Exception as e:
        print(f"  FAIL  {label}: {type(e).__name__}: {str(e)[:150]}")
    return False


async def run():
    client = genai.Client(api_key=techie._get_api_key(), http_options={"api_version": "v1beta"})
    print(f"Model under test: {techie.LIVE_MODEL}\n")

    real = techie.JarvisLive.__new__(techie.JarvisLive)._build_config()
    sys_len = len(str(real.system_instruction or ""))
    print(f"Real system prompt size: {sys_len} characters\n")

    short = "You are Techie, a voice assistant. Use the provided tools when asked."
    tests = [
        ("A. exact real config", real),
        ("B. real, but short system prompt", real.model_copy(update={"system_instruction": short})),
        ("C. real, but no session_resumption", real.model_copy(update={"session_resumption": None})),
        ("D. real, but no speech detection settings", real.model_copy(update={"realtime_input_config": None})),
        ("E. real, but no voice / transcription settings",
         real.model_copy(update={"speech_config": None, "input_audio_transcription": None,
                                 "output_audio_transcription": None})),
    ]
    for label, cfg in tests:
        await attempt(client, label, cfg)

    print("\nHow to read this:")
    print(" - A OK                  -> the config is fine; the problem happens only with live mic audio.")
    print(" - A FAILS, B OK         -> the long system prompt is the cause.")
    print(" - A FAILS, C OK         -> session_resumption is the cause.")
    print(" - A FAILS, D or E OK    -> that setting is the cause.")
    print(" - everything FAILS      -> copy this whole output to me.")


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        sys.exit(0)