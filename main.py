import asyncio
import threading
import json
import sys
import time
import traceback
from pathlib import Path

import pyaudio
from google import genai
from google.genai import types
from ui import JarvisUI
from memory.memory_manager import (
    load_memory,
    update_tone,
    format_memory_for_prompt,
)
from memory.memory_extractor import record_turn, flush_now
from memory.conversation_manager import build_context_block, get_active
from vision.engine import VisionEngine, VisionError

from actions.flight_finder import flight_finder
from actions.open_app         import open_app
from actions.weather_report   import weather_action
from actions.send_message     import send_message
from actions.reminder         import reminder
from actions.computer_settings import computer_settings
from actions.screen_processor import screen_process
from actions.youtube_video    import youtube_video
from actions.cmd_control      import cmd_control
from actions.desktop          import desktop_control
from actions.browser_control  import browser_control
from actions.file_controller  import file_controller
from actions.code_helper      import code_helper
from actions.dev_agent        import dev_agent
from actions.web_search       import web_search as web_search_action
from actions.computer_control import computer_control
from actions.hand_gesture_control import hand_gesture_control
from actions.draw_on_screen import draw_on_screen

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
LIVE_MODEL          = "models/gemini-2.5-flash-native-audio-preview-12-2025"
FORMAT              = pyaudio.paInt16
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024

pya = pyaudio.PyAudio()

def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]

def _load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are JARVIS, Tony Stark's AI assistant. "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )

# NOTE: Per-message memory extraction has been replaced by the batched
# extractor in memory/memory_extractor.py — it uses a dedicated Gemini
# API key ("memory_api_key" in config/api_keys.json) and analyzes the
# conversation every 10 turns in a single call, discarding noise and
# keeping only durable facts. Identity corrections still fire immediately
# via that module's fast-path. See record_turn() calls below.


TOOL_DECLARATIONS = [
    {
        "name": "open_app",
        "description": (
            "Opens any application on the Windows computer. "
            "Use this whenever the user asks to open, launch, or start any app, "
            "website, or program. Always call this tool — never just say you opened it."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "app_name": {
                    "type": "STRING",
                    "description": "Exact name of the application (e.g. 'WhatsApp', 'Chrome', 'Spotify')"
                }
            },
            "required": ["app_name"]
        }
    },
{
    "name": "web_search",
    "description": "Searches the web for any information.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "query":  {"type": "STRING", "description": "Search query"},
            "mode":   {"type": "STRING", "description": "search (default) or compare"},
            "items":  {"type": "ARRAY", "items": {"type": "STRING"}, "description": "Items to compare"},
            "aspect": {"type": "STRING", "description": "price | specs | reviews"}
        },
        "required": ["query"]
    }
},
    {
        "name": "weather_report",
        "description": "Gets real-time weather information for a city.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "city": {"type": "STRING", "description": "City name"}
            },
            "required": ["city"]
        }
    },
    {
        "name": "send_message",
        "description": "Sends a text message via WhatsApp, Telegram, or other messaging platform.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "receiver":     {"type": "STRING", "description": "Recipient contact name"},
                "message_text": {"type": "STRING", "description": "The message to send"},
                "platform":     {"type": "STRING", "description": "Platform: WhatsApp, Telegram, etc."}
            },
            "required": ["receiver", "message_text", "platform"]
        }
    },
    {
        "name": "reminder",
        "description": "Sets a timed reminder using Windows Task Scheduler.",
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "date":    {"type": "STRING", "description": "Date in YYYY-MM-DD format"},
                "time":    {"type": "STRING", "description": "Time in HH:MM format (24h)"},
                "message": {"type": "STRING", "description": "Reminder message text"}
            },
            "required": ["date", "time", "message"]
        }
    },
    {
    "name": "youtube_video",
    "description": (
        "Controls YouTube. Use for: playing videos, summarizing a video's content, "
        "getting video info, or showing trending videos."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "play | summarize | get_info | trending (default: play)"
            },
            "query":  {"type": "STRING", "description": "Search query for play action"},
            "save":   {"type": "BOOLEAN", "description": "Save summary to Notepad (summarize only)"},
            "region": {"type": "STRING", "description": "Country code for trending e.g. TR, US"},
            "url":    {"type": "STRING", "description": "Video URL for get_info action"},
        },
        "required": []
    }
    },
    {
        "name": "screen_process",
        "description": (
            "Captures and analyzes the screen or webcam image. "
            "MUST be called when user asks what is on screen, what you see, "
            "analyze my screen, look at camera, etc. "
            "You have NO visual ability without this tool. "
            "After calling this tool, stay SILENT — the vision module speaks directly."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {
                    "type": "STRING",
                    "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"
                },
                "text": {
                    "type": "STRING",
                    "description": "The question or instruction about the captured image"
                }
            },
            "required": ["text"]
        }
    },
    {
    "name": "computer_settings",
    "description": (
        "Controls the computer: volume, brightness, window management, keyboard shortcuts, "
        "typing text on screen, closing apps, fullscreen, dark mode, WiFi, restart, shutdown, "
        "scrolling, tab management, zoom, screenshots, lock screen, refresh/reload page. "
        "ALSO use for repeated actions: 'refresh 10 times', 'reload page 5 times' → action: reload_n, value: 10. "
        "Use for ANY single computer control command — even if repeated N times. "
        "NEVER route simple computer commands to agent_task."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action":      {"type": "STRING", "description": "The action to perform (if known). For repeated reload: 'reload_n'"},
            "description": {"type": "STRING", "description": "Natural language description of what to do"},
            "value":       {"type": "STRING", "description": "Optional value: volume level, text to type, number of times, etc."}
        },
        "required": []
    }
},
    {
        "name": "browser_control",
        "description": (
            "Controls the web browser. Use for: opening websites, searching the web, "
            "clicking elements, filling forms, scrolling, finding cheapest products, "
            "booking flights, any web-based task."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "go_to | search | click | type | scroll | fill_form | smart_click | smart_type | get_text | press | close"},
                "url":         {"type": "STRING", "description": "URL for go_to action"},
                "query":       {"type": "STRING", "description": "Search query for search action"},
                "selector":    {"type": "STRING", "description": "CSS selector for click/type"},
                "text":        {"type": "STRING", "description": "Text to click or type"},
                "description": {"type": "STRING", "description": "Element description for smart_click/smart_type"},
                "direction":   {"type": "STRING", "description": "up or down for scroll"},
                "key":         {"type": "STRING", "description": "Key name for press action"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "file_controller",
        "description": (
            "Manages files and folders. Use for: listing files, creating/deleting/moving/copying "
            "files, reading file contents, finding files by name or extension, checking disk usage, "
            "organizing the desktop, getting file info."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action":      {"type": "STRING", "description": "list | create_file | create_folder | delete | move | copy | rename | read | write | find | largest | disk_usage | organize_desktop | info"},
                "path":        {"type": "STRING", "description": "File/folder path or shortcut: desktop, downloads, documents, home"},
                "destination": {"type": "STRING", "description": "Destination path for move/copy"},
                "new_name":    {"type": "STRING", "description": "New name for rename"},
                "content":     {"type": "STRING", "description": "Content for create_file/write"},
                "name":        {"type": "STRING", "description": "File name to search for"},
                "extension":   {"type": "STRING", "description": "File extension to search (e.g. .pdf)"},
                "count":       {"type": "INTEGER", "description": "Number of results for largest"},
            },
            "required": ["action"]
        }
    },
    {
        "name": "cmd_control",
        "description": (
            "Runs CMD/terminal commands by understanding natural language. "
            "Use when user wants to: find large files, check disk space, list processes, "
            "get system info, navigate folders, check network, find files by name, "
            "or do ANYTHING in the command line they don't know how to do themselves."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "task":    {"type": "STRING", "description": "Natural language description of what to do. Example: 'find the 10 largest files on C drive'"},
                "visible": {"type": "BOOLEAN", "description": "Open visible CMD window so user can see. Default: true"},
                "command": {"type": "STRING", "description": "Optional: exact command if already known"},
            },
            "required": ["task"]
        }
    },
    {
        "name": "desktop_control",
        "description": (
            "Controls the desktop. Use for: changing wallpaper, organizing desktop files, "
            "cleaning the desktop, listing desktop contents, or ANY other desktop-related task "
            "the user describes in natural language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING", "description": "wallpaper | wallpaper_url | organize | clean | list | stats | task"},
                "path":   {"type": "STRING", "description": "Image path for wallpaper"},
                "url":    {"type": "STRING", "description": "Image URL for wallpaper_url"},
                "mode":   {"type": "STRING", "description": "by_type or by_date for organize"},
                "task":   {"type": "STRING", "description": "Natural language description of any desktop task"},
            },
            "required": ["action"]
        }
    },
    {
    "name": "code_helper",
    "description": (
        "Writes, edits, explains, runs, or self-builds code files. "
        "Use for ANY coding request: writing a script, fixing a file, "
        "editing existing code, running a file, or building and testing automatically. "
        "Use action 'fix_on_screen' ONLY when the user explicitly asks to fix, rewrite, "
        "or correct an error line directly ON SCREEN (e.g. 'fix that line on screen', "
        "'rewrite the error line') — this physically takes control of the mouse and "
        "keyboard to select and retype the line, so never use it for a plain question "
        "or explanation."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action":      {"type": "STRING", "description": "write | edit | explain | run | build | screen_debug | optimize | fix_on_screen | auto (default: auto)"},
            "description": {"type": "STRING", "description": "What the code should do, or what change to make"},
            "language":    {"type": "STRING", "description": "Programming language (default: python)"},
            "output_path": {"type": "STRING", "description": "Where to save the file (full path or filename)"},
            "file_path":   {"type": "STRING", "description": "Path to existing file for edit / explain / run / build / fix_on_screen"},
            "code":        {"type": "STRING", "description": "Raw code string for explain"},
            "args":        {"type": "STRING", "description": "CLI arguments for run/build"},
            "timeout":     {"type": "INTEGER", "description": "Execution timeout in seconds (default: 30)"},
        },
        "required": ["action"]
    }
    },
    {
    "name": "dev_agent",
    "description": (
        "Builds complete multi-file projects from scratch. "
        "Plans structure, writes all files, installs dependencies, "
        "opens VSCode, runs the project, and fixes errors automatically. "
        "Use for any project larger than a single script."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "description":  {"type": "STRING", "description": "What the project should do"},
            "language":     {"type": "STRING", "description": "Programming language (default: python)"},
            "project_name": {"type": "STRING", "description": "Optional project folder name"},
            "timeout":      {"type": "INTEGER", "description": "Run timeout in seconds (default: 30)"},
        },
        "required": ["description"]
    }
    },
    {
    "name": "agent_task",
    "description": (
        "Executes complex multi-step tasks that require MULTIPLE DIFFERENT tools. "
        "Always respond to the user in the language they spoke. "
        "Examples: 'research X and save to file', 'find files and organize them', "
        "'fill a form on a website', 'write and test code'. "
        "DO NOT use for simple computer commands like volume, refresh, close, scroll, "
        "minimize, screenshot, restart, shutdown — use computer_settings for those. "
        "DO NOT use if the task can be done with a single tool call."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "goal": {
                "type": "STRING",
                "description": "Complete description of what needs to be accomplished"
            },
            "priority": {
                "type": "STRING",
                "description": "low | normal | high (default: normal)"
            }
        },
        "required": ["goal"]
    }
},
    {
    "name": "computer_control",
    "description": (
        "Direct computer control: type text, click buttons, use keyboard shortcuts, "
        "scroll, move mouse, take screenshots, fill forms, find elements on screen. "
        "Use when the user wants to interact with any app on the computer directly. "
        "Can generate random data for forms or use user's real info from memory."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action":      {"type": "STRING", "description": "type | smart_type | click | double_click | right_click | hotkey | press | scroll | move | copy | paste | screenshot | wait | clear_field | focus_window | screen_find | screen_click | random_data | user_data"},
            "text":        {"type": "STRING", "description": "Text to type or paste"},
            "x":           {"type": "INTEGER", "description": "X coordinate for click/move"},
            "y":           {"type": "INTEGER", "description": "Y coordinate for click/move"},
            "keys":        {"type": "STRING", "description": "Key combination e.g. 'ctrl+c'"},
            "key":         {"type": "STRING", "description": "Single key to press e.g. 'enter'"},
            "direction":   {"type": "STRING", "description": "Scroll direction: up | down | left | right"},
            "amount":      {"type": "INTEGER", "description": "Scroll amount (default: 3)"},
            "seconds":     {"type": "NUMBER", "description": "Seconds to wait"},
            "title":       {"type": "STRING", "description": "Window title for focus_window"},
            "description": {"type": "STRING", "description": "Element description for screen_find/screen_click"},
            "type":        {"type": "STRING", "description": "Data type for random_data: name|email|username|password|phone|birthday|address"},
            "field":       {"type": "STRING", "description": "Field for user_data: name|email|city"},
            "clear_first": {"type": "BOOLEAN", "description": "Clear field before typing (default: true)"},
            "path":        {"type": "STRING", "description": "Save path for screenshot"},
        },
        "required": ["action"]
    }
},

{
    "name": "flight_finder",
    "description": (
        "Searches for flights on Google Flights and speaks the best options. "
        "Use when user asks about flights, plane tickets, uçuş, bilet, etc."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "origin":       {"type": "STRING",  "description": "Departure city or airport code"},
            "destination":  {"type": "STRING",  "description": "Arrival city or airport code"},
            "date":         {"type": "STRING",  "description": "Departure date (any format)"},
            "return_date":  {"type": "STRING",  "description": "Return date for round trips"},
            "passengers":   {"type": "INTEGER", "description": "Number of passengers (default: 1)"},
            "cabin":        {"type": "STRING",  "description": "economy | premium | business | first"},
            "save":         {"type": "BOOLEAN", "description": "Save results to Notepad"},
        },
        "required": ["origin", "destination", "date"]
    }
},
{
    "name": "draw_on_screen",
    "description": (
        "General drawing tool. Draws or writes ANYTHING on the user's desktop (surface=screen) or on the "
        "live webcam picture (surface=camera), and edits it afterwards. "
        "Examples: 'draw a cube' / 'now make it taller' (action=modify); 'write HELLO on screen'; "
        "'label me as Garv on camera' (surface=camera, shape=label, text=Garv, anchor=face - the tag follows his face); "
        "'put a spinning cube on my head' (anchor=face:above, spin=60); 'take a photo' (action=snapshot); "
        "'clear' / 'close'. "
        "Shapes: cube, box, pyramid, cylinder, cone, sphere, mesh (custom 3D from vertices/edges/faces), line, arrow, "
        "rect, square, circle, ellipse, triangle, polygon, polyline, text, label, frame. "
        "For follow-ups ALWAYS use action=modify on the existing object, never draw a copy. "
        "For several objects at once or anything not covered, send ops: a JSON list of objects with these same fields. "
        "Sizes are pixels, x/y are percent of the screen. The result reports current dimensions."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action":  {"type": "STRING",  "description": "draw (default), modify, remove, clear, list, snapshot or close"},
            "surface": {"type": "STRING",  "description": "screen (default) or camera"},
            "shape":   {"type": "STRING",  "description": "Shape to draw, e.g. cube, label"},
            "name":    {"type": "STRING",  "description": "Optional name of the object to create or modify"},
            "color":   {"type": "STRING",  "description": "Colour name or hex"},
            "text":    {"type": "STRING",  "description": "Text for shape=text or label"},
            "anchor":  {"type": "STRING",  "description": "camera only: face, or face:above / face:below / face:left / face:right / face:center"},
            "x":       {"type": "NUMBER",  "description": "Horizontal position in percent, 50 is centre"},
            "y":       {"type": "NUMBER",  "description": "Vertical position in percent, 50 is centre"},
            "width":   {"type": "NUMBER",  "description": "Width in pixels"},
            "height":  {"type": "NUMBER",  "description": "Height in pixels"},
            "depth":   {"type": "NUMBER",  "description": "Depth in pixels (3D shapes)"},
            "scale":   {"type": "NUMBER",  "description": "modify: multiply all dimensions, 2 = twice as big"},
            "solid":   {"type": "BOOLEAN", "description": "Filled and shaded instead of wireframe"},
            "spin":    {"type": "NUMBER",  "description": "Degrees per second to spin a 3D shape, 0 stops"},
            "ops":     {"type": "STRING",  "description": "JSON list of objects, each with the fields of this tool, applied in order (scenes, several things at once)"},
            "extra":   {"type": "STRING",  "description": "JSON object for advanced fields: rotation_x/y/z, dx, dy, x2, y2, size, width_scale, height_scale, depth_scale, line_width, points (flat percent list), vertices, edges, faces, bracket, animate"}
        },
        "required": []
    }
},
{
    "name": "hand_gesture_control",
    "description": (
        "Controls the mouse and computer using hand gestures detected via the webcam. "
        "Use when the user says 'gesture control', 'hand control', 'control mouse with hand', "
        "'start gesture mode', 'stop gesture', 'gesture status', or any similar phrase. "
        "Gestures: one finger = move mouse, two fingers = click, "
        "open palm up/down = scroll, open palm wave left/right = switch windows."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "start | stop | status  (default: start)"
            }
        },
        "required": []
    }
}
]

class JarvisLive:

    def __init__(self, ui: JarvisUI):
        self.ui             = ui
        self.session        = None
        self.audio_in_queue = None
        self.out_queue      = None
        self._loop          = None

        # ── Techie Vision engine + per-conversation in-memory image cache ──
        # The cache is never written to disk — the conversation transcript
        # (analysis text) is what persists, so follow-up questions keep
        # their image context without storing image binaries.
        try:
            self.vision      = VisionEngine()
        except Exception as e:
            print(f"[Vision] ⚠️ engine init failed: {e}")
            self.vision = None
        self._vision_ctx = {}   # conversation id -> {bytes, mime, filename}

    def speak(self, text: str):
        """Thread-safe speak — any thread can call this."""
        if not self._loop or not self.session:
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
         )
    
    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime 

        memory  = load_memory()
        mem_str = format_memory_for_prompt(memory)

        sys_prompt = _load_system_prompt()

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders. "
            f"If user says 'in 2 minutes', add 2 minutes to this time.\n\n"
        )

        # ── active-conversation context (per-chat memory) ───────────────
        conv_ctx = build_context_block(get_active())

        if mem_str:
            sys_prompt = time_ctx + mem_str + "\n\n" + sys_prompt
        else:
            sys_prompt = time_ctx + sys_prompt

        if conv_ctx:
            sys_prompt = sys_prompt + "\n\n" + conv_ctx

        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            output_audio_transcription={},
            input_audio_transcription={},
            system_instruction=sys_prompt,
            tools=[{"function_declarations": TOOL_DECLARATIONS}],
            session_resumption=types.SessionResumptionConfig(),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name="Charon" 
                    )
                )
            ),
            # Wait for the user to finish the FULL instruction before the
            # model starts responding — LOW end-of-speech sensitivity plus
            # a longer required silence gap means normal mid-sentence
            # pauses (breathing, "umm", thinking) don't get treated as the
            # end of the turn. LOW start-of-speech sensitivity likewise
            # avoids the turn being kicked off by stray noise.
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    disabled=False,
                    start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
                    end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
                    prefix_padding_ms=100,
                    silence_duration_ms=900,
                )
            ),
        )

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        print(f"[JARVIS] 🔧 TOOL: {name}  ARGS: {args}")

        loop   = asyncio.get_event_loop()
        result = "Done."

        try:
            if name == "open_app":
                r = await loop.run_in_executor(
                    None, lambda: open_app(parameters=args, response=None, player=self.ui)
                )
                result = r or f"Opened {args.get('app_name')} successfully."

            elif name == "weather_report":
                r = await loop.run_in_executor(
                    None, lambda: weather_action(parameters=args, player=self.ui)
                )
                result = r or f"Weather report for {args.get('city')} delivered."

            elif name == "browser_control":
                r = await loop.run_in_executor(
                    None, lambda: browser_control(parameters=args, player=self.ui)
                )
                result = r or "Browser action completed."

            elif name == "file_controller":
                r = await loop.run_in_executor(
                    None, lambda: file_controller(parameters=args, player=self.ui)
                )
                result = r or "File operation completed."

            elif name == "send_message":
                r = await loop.run_in_executor(
                    None, lambda: send_message(
                        parameters=args, response=None,
                        player=self.ui, session_memory=None
                    )
                )
                result = r or f"Message sent to {args.get('receiver')}."

            elif name == "reminder":
                r = await loop.run_in_executor(
                    None, lambda: reminder(parameters=args, response=None, player=self.ui)
                )
                result = r or f"Reminder set for {args.get('date')} at {args.get('time')}."

            elif name == "youtube_video":
                r = await loop.run_in_executor(
                    None, lambda: youtube_video(parameters=args, response=None, player=self.ui)
                )
                result = r or "Done."

            elif name == "screen_process":
                threading.Thread(
                    target=screen_process,
                    kwargs={"parameters": args, "response": None,
                            "player": self.ui, "session_memory": None},
                    daemon=True
                ).start()
                result = (
                    "Vision module activated. "
                    "Stay completely silent — vision module will speak directly."
                )

            elif name == "computer_settings":
                r = await loop.run_in_executor(
                    None, lambda: computer_settings(
                        parameters=args, response=None, player=self.ui
                    )
                )
                result = r or "Done."

            elif name == "cmd_control":
                r = await loop.run_in_executor(
                    None, lambda: cmd_control(parameters=args, player=self.ui)
                )
                result = r or "Command executed."

            elif name == "desktop_control":
                r = await loop.run_in_executor(
                    None, lambda: desktop_control(parameters=args, player=self.ui)
                )
                result = r or "Desktop action completed."
            elif name == "code_helper":
                r = await loop.run_in_executor(
                    None, lambda: code_helper(
                        parameters=args,
                        player=self.ui,
                        speak=self.speak 
                    )
                )
                result = r or "Done."

            elif name == "dev_agent":
                r = await loop.run_in_executor(
                    None, lambda: dev_agent(
                        parameters=args,
                        player=self.ui,
                        speak=self.speak
                    )
                )
                result = r or "Done."
            elif name == "agent_task":
                goal         = args.get("goal", "")
                priority_str = args.get("priority", "normal").lower()

                from agent.task_queue import get_queue, TaskPriority
                priority_map = {
                    "low":    TaskPriority.LOW,
                    "normal": TaskPriority.NORMAL,
                    "high":   TaskPriority.HIGH,
                }
                priority = priority_map.get(priority_str, TaskPriority.NORMAL)

                queue   = get_queue()
                task_id = queue.submit(
                    goal=goal,
                    priority=priority,
                    speak=self.speak,
                )
                result = f"Task started (ID: {task_id}). I'll update you as I make progress, sir."

            elif name == "web_search":
                r = await loop.run_in_executor(
                    None, lambda: web_search_action(parameters=args, player=self.ui)
                    )
                result = r or "Search completed."
            elif name == "computer_control":
                # If the model asks for user_data, read from long_term.json
                # instead of letting the action module return random/fake data.
                if args.get("action") == "user_data":
                    field    = args.get("field", "name").lower()
                    mem      = load_memory()
                    identity = mem.get("identity", {})
                    notes    = mem.get("notes", {})
                    field_map = {
                        "name":  identity.get("name",  {}).get("value"),
                        "age":   identity.get("age",   {}).get("value"),
                        "city":  identity.get("city",  {}).get("value"),
                        "email": notes.get("email",    {}).get("value"),
                        "job":   notes.get("job",      {}).get("value"),
                    }
                    value = field_map.get(field)
                    if value:
                        result = value
                        print(f"[JARVIS] 🧠 user_data[{field}] → {value} (from memory)")
                    else:
                        result = f"I don\'t have your {field} stored yet, sir."
                else:
                    r = await loop.run_in_executor(
                        None, lambda: computer_control(parameters=args, player=self.ui)
                    )
                    result = r or "Done."

            elif name == "flight_finder":
                r = await loop.run_in_executor(
                    None, lambda: flight_finder(parameters=args, player=self.ui)
                )
                result = r or "Done."

            elif name == "draw_on_screen":
                r = await loop.run_in_executor(
                    None, lambda: draw_on_screen(parameters=args, player=self.ui)
                )
                result = r or "Done."

            elif name == "hand_gesture_control":
                r = await loop.run_in_executor(
                    None, lambda: hand_gesture_control(parameters=args, player=self.ui)
                )
                result = r or "Done."

            else:
                result = f"Unknown tool: {name}"
            
        except Exception as e:
            result = f"Tool '{name}' failed: {e}"
            traceback.print_exc()

        print(f"[JARVIS] 📤 {name} → {result[:80]}")

        return types.FunctionResponse(
            id=fc.id,
            name=name,
            response={"result": result}
        )

    def _on_conversation_changed(self, cid=None):
        """
        Called (from a daemon thread) when the user switches or deletes the
        active conversation. Closes the live session; the outer run() loop
        reconnects within ~3 s and rebuilds the system prompt with the new
        conversation's transcript as context.
        """
        sess = self.session
        self.session = None
        if sess is None:
            return
        # keep the in-memory image cache bounded (one entry per conversation)
        if len(self._vision_ctx) > 4:
            self._vision_ctx.pop(next(iter(self._vision_ctx)))
        print(f"[JARVIS] 🔄 conversation changed → restarting live session (ctx: {cid})")
        try:
            # Close from the event loop so the context manager exits cleanly.
            asyncio.run_coroutine_threadsafe(sess.__aexit__(None, None, None),
                                             self._loop).result(timeout=5)
        except Exception as e:
            print(f"[JARVIS] ⚠️ session close during switch: {e}")

    def send_text_command(self, text: str):
        """
        Injects a typed command into the live Gemini session
        exactly as if the user had spoken it.
        Called from the UI thread via a daemon thread.
        """
        if not self._loop or not self.session:
            self.ui.write_log("SYS: Not connected yet — please wait.")
            return

        # Feed typed input to tone engine too (zero API cost)
        if text and len(text.strip()) > 3:
            update_tone(text.strip())

        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"parts": [{"text": text}]},
                turn_complete=True,
            ),
            self._loop,
        )

    # ─────────────────────────────────────────────────────────────────────────
    #  Techie Vision — image analysis pipeline (worker-thread entry)
    # ─────────────────────────────────────────────────────────────────────────
    def _handle_vision(self, question, image_bytes, mime_type, filename):
        """
        Analyze an uploaded image (or a follow-up that reuses the cached
        image of the current conversation) and deliver the result through
        the normal chat pipeline: log it, persist it, speak a brief, and
        restart the live session so follow-ups inherit the image context.
        """
        cid = get_active()
        if image_bytes is not None:
            self._vision_ctx[cid] = {
                "bytes": image_bytes, "mime": mime_type, "filename": filename}
        ctx = self._vision_ctx.get(cid)
        if ctx is None or self.vision is None:
            self.ui.show_vision_error(
                "No image attached — attach an image first, sir.")
            return
        if self.vision is None:
            self.ui.show_vision_error("Vision engine failed to initialise.")
            return

        self.ui.set_vision_state("analyzing")
        try:
            result = self.vision.analyze(ctx["bytes"], question, ctx["mime"])
        except VisionError as e:
            print(f"[Vision] ⚠️ {e.kind}: {e.message}")
            self.ui.show_vision_error(e.message)
            return
        except Exception as e:
            print(f"[Vision] ⚠️ unexpected: {e}")
            self.ui.show_vision_error(f"Analysis failed: {e}")
            return

        # response lands in the existing chat UI and conversation store
        self.ui.write_log(f"Jarvis: {result}")
        self.ui.set_vision_state("complete")

        # Restart the live session FIRST so its system prompt picks up the
        # stored transcript (which now includes this analysis) as image
        # context — follow-ups like "how do I fix it?" then resolve "it"
        # without requiring the image to be re-uploaded.
        self._restart_for_context(cid)
        # Speak a short version once the new session is live, so the
        # restart never cuts the spoken analysis off.
        self._speak_when_ready(self._brief(result))

    @staticmethod
    def _brief(text: str) -> str:
        """First sentence-ish of the analysis, for spoken delivery."""
        t = " ".join(str(text or "").split())
        if len(t) <= 240:
            return t
        head = t[:240]
        cut = max(head.rfind(". "), head.rfind("! "), head.rfind("? "))
        return (head[:cut + 1] if cut > 60 else head) + " …"

    def _restart_for_context(self, cid):
        try:
            self._on_conversation_changed(cid)
        except Exception as e:
            print(f"[Vision] ⚠️ context restart failed: {e}")

    def _speak_when_ready(self, text, timeout=25):
        if not text:
            return

        def wait_and_speak():
            t0 = time.time()
            while time.time() - t0 < timeout:
                if self.session is not None and self._loop is not None:
                    self.speak(text)
                    return
                time.sleep(0.5)

        threading.Thread(target=wait_and_speak, daemon=True).start()

    async def _send_realtime(self):
        while True:
            msg = await self.out_queue.get()
            await self.session.send_realtime_input(media=msg)

    async def _listen_audio(self):
        print("[JARVIS] 🎤 Mic started")
        stream = await asyncio.to_thread(
            pya.open,
            format=FORMAT,
            channels=CHANNELS,
            rate=SEND_SAMPLE_RATE,
            input=True,
            frames_per_buffer=CHUNK_SIZE,
        )
        try:
            while True:
                data = await asyncio.to_thread(
                    stream.read, CHUNK_SIZE, exception_on_overflow=False
                )
                await self.out_queue.put({"data": data, "mime_type": "audio/pcm"})
        except Exception as e:
            print(f"[JARVIS] ❌ Mic error: {e}")
            raise
        finally:
            stream.close()

    async def _receive_audio(self):
        print("[JARVIS] 👂 Recv started")
        out_buf = []
        in_buf  = []

        try:
            while True:
                turn = self.session.receive()
                async for response in turn:

                    if response.data:
                        self.audio_in_queue.put_nowait(response.data)

                    if response.server_content:
                        sc = response.server_content

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = sc.input_transcription.text.strip()
                            if txt:
                                in_buf.append(txt)

                        if sc.output_transcription and sc.output_transcription.text:
                            txt = sc.output_transcription.text.strip()
                            if txt:
                                out_buf.append(txt)

                        if sc.turn_complete:
                            full_in  = ""
                            full_out = ""

                            if in_buf:
                                full_in = " ".join(in_buf).strip()
                                if full_in:
                                    self.ui.write_log(f"You: {full_in}")
                            in_buf = []

                            if out_buf:
                                full_out = " ".join(out_buf).strip()
                                if full_out:
                                    self.ui.write_log(f"Jarvis: {full_out}")
                            out_buf = []

                            if full_in and len(full_in) > 5:
                                # Tone detection — runs inline, costs 0 API calls
                                update_tone(full_in)

                                # Batched memory extraction — adds to rolling buffer,
                                # fires ONE API call (dedicated memory key) every 10 turns.
                                # Identity corrections bypass the batch and fire immediately.
                                record_turn(full_in, full_out)

                    if response.tool_call:
                        fn_responses = []
                        for fc in response.tool_call.function_calls:
                            print(f"[JARVIS] 📞 Tool call: {fc.name}")
                            fr = await self._execute_tool(fc)
                            fn_responses.append(fr)
                        await self.session.send_tool_response(
                            function_responses=fn_responses
                        )

        except Exception as e:
            print(f"[JARVIS] ❌ Recv error: {e}")
            traceback.print_exc()
            raise

    async def _play_audio(self):
        print("[JARVIS] 🔊 Play started")
        stream = await asyncio.to_thread(
            pya.open,
            format=FORMAT,
            channels=CHANNELS,
            rate=RECEIVE_SAMPLE_RATE,
            output=True,
        )
        try:
            while True:
                chunk = await self.audio_in_queue.get()
                await asyncio.to_thread(stream.write, chunk)
        except Exception as e:
            print(f"[JARVIS] ❌ Play error: {e}")
            raise
        finally:
            stream.close()

    async def run(self):
        client = genai.Client(
            api_key=_get_api_key(),
            http_options={"api_version": "v1beta"}
        )

        while True:
            try:
                print("[JARVIS] 🔌 Connecting...")
                config = self._build_config()

                async with (
                    client.aio.live.connect(model=LIVE_MODEL, config=config) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session        = session
                    self._loop          = asyncio.get_event_loop() 
                    self.audio_in_queue = asyncio.Queue()
                    self.out_queue      = asyncio.Queue(maxsize=10)

                    print("[JARVIS] ✅ Connected.")
                    self.ui.write_log("JARVIS online.")
                    self.ui.set_text_command_callback(self.send_text_command)
                    self.ui.set_vision_command_callback(self._handle_vision)

                    # When the user switches conversations, close the live
                    # session — the reconnect loop rebuilds the prompt with
                    # the newly active conversation's transcript.
                    self.ui.set_conversation_change_callback(
                        self._on_conversation_changed)

                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())

            except Exception as e:
                print(f"[JARVIS] ⚠️  Error: {e}")
                traceback.print_exc()

            print("[JARVIS] 🔄 Reconnecting in 3s...")
            await asyncio.sleep(3)

def main():
    ui = JarvisUI("JARVIS_FACE.mp4")

    def runner():
        ui.wait_for_api_key()
        
        jarvis = JarvisLive(ui)
        try:
            asyncio.run(jarvis.run())
        except KeyboardInterrupt:
            print("\n🔴 Shutting down...")
        finally:
            # Flush any partial batch (<10 turns) so it isn't lost on exit
            flush_now()

    threading.Thread(target=runner, daemon=True).start()
    ui.root.mainloop()

if __name__ == "__main__":
    main()