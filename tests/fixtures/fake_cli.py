"""Procesos CLI sintéticos: sin red, cuentas ni credenciales reales."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

profile, mode, state = sys.argv[1:4]
args = sys.argv[4:]
if "status" in args:
    if mode == "auth":
        print('{"loggedIn":false}')
        sys.exit(1)
    if mode == "api":
        print('{"loggedIn":true,"authMethod":"api_key","subscriptionType":null}'
              if profile == "claude" else "Logged in using an API key")
        sys.exit(0)
    print(json.dumps({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro"})
          if profile == "claude" else "Logged in using ChatGPT")
    sys.exit(0)
prompt = sys.stdin.read()
if mode == "hang":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    Path(state).write_text(json.dumps([os.getpid(), child.pid]))
    time.sleep(60)
if mode == "huge":
    print("x" * (2 * 1024 * 1024), flush=True)
    time.sleep(60)
if mode == "malformed":
    print("no-json", flush=True)
    sys.exit(0)
if mode == "error":
    print(json.dumps({"type": "result", "is_error": True, "result": "usage limit reached"})
          if profile == "claude" else json.dumps({"type": "turn.failed", "error": {"message": "usage limit reached"}}))
    sys.exit(1)
if mode == "script":
    path = Path(state)
    script = json.loads(path.read_text())
    text = script.pop(0)
    path.write_text(json.dumps(script))
elif mode == "inspect":
    Path(state).write_text(json.dumps({"args": args, "env_keys": list(os.environ), "cwd": os.getcwd(),
                                     "prompt": prompt}))
    text = "Respuesta de prueba\n"
else:
    text = "Hola desde el CLI\nSegunda línea.\n"


def emit(data):
    print(json.dumps(data), flush=True)


if profile == "claude":
    for part in [text[:len(text)//2], text[len(text)//2:]]:
        emit({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {
            "type": "text_delta", "text": part}}})
        time.sleep(.01)
    emit({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})
    emit({"type": "result", "result": text, "usage": {"input_tokens": 10, "output_tokens": 5}})
else:
    emit({"type": "thread.started", "thread_id": "test-thread"})
    emit({"type": "item.completed", "item": {"type": "agent_message", "text": text}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}})
