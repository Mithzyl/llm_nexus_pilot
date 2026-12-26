"""Loopback-only Chat Completions fixtures for the model pool browser acceptance run."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PRIMARY = "opencode"
SECONDARY = "deepseek"
TARGETS = {PRIMARY: ("mock-primary", 18039), SECONDARY: ("mock-backup", 18040)}
CASES = (
    "QUICK",
    "BUSY",
    "PARALLEL",
    "AGENT",
    "COOLDOWN",
    "RECOVER",
    "AFTER",
    "UNKNOWN",
    "AUTO",
    "MEDIUM",
    "OFF",
)


class ProviderLedger:
    """Count the actual inbound HTTP requests and gate specific test steps without real inference."""

    def __init__(self):
        """Use distinct gates for each pause. Retain only attributed call metadata."""
        self.lock = threading.Lock()
        self.calls = []
        self.gates = {case: threading.Event() for case in ("QUICK", "BUSY", "AGENT")}

    def snapshot(self):
        """Return a stable, body-free view even while another thread waits for the browser."""
        with self.lock:
            return [dict(item) for item in self.calls]

    def handle(self, provider, body):
        """Identify the synthetic case; retain only tool and allowlisted wire-control facts."""
        messages = body["messages"]
        text = json.dumps(messages)
        markers = re.findall(r"P03-([A-Z]+)", text)
        if (
            not markers
            or markers[-1] not in CASES
            or body["model"] != TARGETS[provider][0]
        ):
            return 400, {}
        case = markers[-1]
        has_result = any(
            m.get("role") == "tool" and m.get("tool_call_id") == "p03-files"
            for m in messages
        )
        tool = case in ("AGENT", "AFTER") and not has_result
        status = 200
        if case == "AGENT" and provider == PRIMARY and not has_result:
            status = 429
        elif case == "AFTER" and has_result:
            status = 429
        elif case == "UNKNOWN":
            status = 503
        if (
            tool
            and status == 200
            and not any(
                t["function"]["name"] == "list_run_files" for t in body.get("tools", [])
            )
        ):
            status = 400
        wait = status == 200 and (
            case in {"QUICK", "BUSY"} or (case == "AGENT" and has_result)
        )
        thinking = body.get("thinking", {}).get("type")
        effort = body.get("reasoning_effort")
        item = {
            "case": case,
            "provider": provider,
            "http": status,
            "stream": bool(body.get("stream")),
            "tool_result_received": has_result,
            "issued_tool": tool and status == 200,
            "waiting": wait,
            "thinking": thinking if thinking in ("enabled", "disabled") else None,
            "reasoning_effort": effort if effort in ("low", "high", "max") else None,
            "has_reasoning_controls": any(
                field in body for field in ("reasoning", "thinking", "reasoning_effort")
            ),
        }
        with self.lock:
            self.calls.append(item)
        if wait:
            released = self.gates[case].wait(150)
            with self.lock:
                item["waiting"] = False
                if not released:
                    item["http"] = status = 504
        if status != 200:
            return status, {"error": {"message": "Synthetic provider rejection"}}
        if tool:
            return 200, {
                "tool_calls": [
                    {
                        "id": "p03-files",
                        "type": "function",
                        "function": {"name": "list_run_files", "arguments": "{}"},
                    }
                ]
            }
        return 200, {"content": f"P03-{case} / {body['model']} / 已完成"}


def start_provider(ledger, provider):
    """Serve one provider on a fixed loopback socket; never log request bodies or credentials."""

    class Handler(BaseHTTPRequestHandler):
        """Emit complete local JSON or actual SSE frames through the ordinary provider codec."""

        def log_message(self, *_args):
            """Suppress raw access log fields."""

        def do_POST(self):
            """Return fixed counters per simulated generation; failed admission returns no usage."""
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size < 2_000_000 or self.path != "/v1/chat/completions":
                self.send_error(400)
                return
            request = json.loads(self.rfile.read(size))
            status, message = ledger.handle(provider, request)
            base = {"id": "mock-turn", "model": request["model"]}
            usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
            stream = request.get("stream") and status == 200
            if status != 200:
                raw = json.dumps(message)
            else:
                finish = "tool_calls" if "tool_calls" in message else "stop"
                if stream:
                    if "tool_calls" in message:
                        message["tool_calls"][0]["index"] = 0
                    frames = [
                        {
                            **base,
                            "choices": [
                                {"index": 0, "delta": message, "finish_reason": None}
                            ],
                        },
                        {
                            **base,
                            "choices": [
                                {"index": 0, "delta": {}, "finish_reason": finish}
                            ],
                            "usage": usage,
                        },
                    ]
                    raw = "".join("data: " + json.dumps(v) + "\n\n" for v in frames)
                    raw += "data: [DONE]\n\n"
                else:
                    raw = json.dumps(
                        {
                            **base,
                            "choices": [
                                {
                                    "index": 0,
                                    "message": {"role": "assistant", **message},
                                    "finish_reason": finish,
                                }
                            ],
                            "usage": usage,
                        }
                    )
            encoded = raw.encode()
            self.send_response(status)
            self.send_header(
                "Content-Type", "text/event-stream" if stream else "application/json"
            )
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer(("127.0.0.1", TARGETS[provider][1]), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
