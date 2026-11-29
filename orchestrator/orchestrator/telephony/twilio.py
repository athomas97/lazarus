"""Outbound calls through Twilio, with call audio bridged to a SecretaryCall over a Media Streams WebSocket.

Flow:
  1. REST: create a call to the employee with Url=https://PUBLIC/twiml?call_id=... (Twilio POSTs to it). That endpoint, on the
     same port as the WebSocket, returns TwiML `<Connect><Stream url=wss://PUBLIC/...>` pointing Twilio at our
     WebSocket. (Inline `Twiml` is rejected by trial accounts.) A one-time call_id travels as a stream parameter.
  2. When the employee answers, Twilio connects the WebSocket and sends `start`. Only then do we open the voice
     session (an unanswered ring costs nothing).
  3. Audio is bridged both ways (µ-law 8 kHz). Backend set to g711_ulaw: passthrough. Otherwise: converted.
  4. Barge-in: when the voice backend reports the caller started speaking, send Twilio `clear` to flush its buffer.
  5. Hang up on goodbye (after the audio has played), at LAZARUS_CALL_MAX_MINUTES, or on error.

Credentials are SecretStr in settings and are used only inside the HTTP call. They never reach logs or errors.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from websockets.asyncio.server import Server, ServerConnection, serve

from orchestrator.activity import ActivityLog
from orchestrator.config import Settings
from orchestrator.models import CallOutcome, Employee
from orchestrator.telephony.audio import PhoneAudioConverter
from orchestrator.telephony.base import StartCall

RING_TIMEOUT_S = 45  # how long to wait for the employee to pick up
STATUS_POLL_S = 3
GOODBYE_DRAIN_S = 8  # max wait for the goodbye audio to finish playing before hanging up
WS_PATH = "/twilio-media"
TWIML_PATH = "/twiml"
NO_ANSWER_STATUSES = {"busy", "no-answer", "canceled"}


class TwilioError(Exception):
    """A Twilio REST call failed. Messages carry the HTTP status only, never credentials or phone numbers."""


@dataclass
class _Pending:
    start: StartCall
    done: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    connected: asyncio.Event = field(default_factory=asyncio.Event)
    claimed: bool = False


def twiml_for(ws_url: str, call_id: str) -> str:
    return (f"<Response><Connect><Stream url={quoteattr(ws_url)}>"
            f"<Parameter name=\"call_id\" value={quoteattr(call_id)}/></Stream></Connect></Response>")


def spoken_twiml(text: str) -> str:
    return f"<Response><Say>{escape(text)}</Say><Hangup/></Response>"


class TwilioTelephony:
    name = "twilio"

    def __init__(self, settings: Settings, activity: ActivityLog, *, backend_audio_format: str, port: int = 8765, read_only: bool = False):
        self.s = settings
        self.activity = activity
        self.passthrough = backend_audio_format == "g711_ulaw"
        self.port = port
        self.read_only = read_only
        self._announcements: dict[str, str] = {}
        self._announced: set[str] = set()
        self._server_lock = asyncio.Lock()
        self._pending: dict[str, _Pending] = {}
        self._server: asyncio.Server | None = None  # the public front door
        self._ws_server: Server | None = None  # the WebSocket server behind it
        self._ws_port = 0
        self._sid = settings.twilio_account_sid.get_secret_value() if settings.twilio_account_sid else ""
        base = (settings.public_base_url or "").rstrip("/")
        self.http_url = base
        self.ws_url = base.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + WS_PATH

    # ------------------------------------------------------------ REST (stdlib, off the event loop)
    def _request(self, method: str, path: str, data: dict[str, str] | None = None) -> dict[str, Any]:
        token = self.s.twilio_auth_token.get_secret_value() if self.s.twilio_auth_token else ""
        url = f"https://api.twilio.com/2010-04-01/Accounts/{self._sid}/{path}.json"
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(url, data=body, method=method)
        req.add_header("Authorization", "Basic " + base64.b64encode(f"{self._sid}:{token}".encode()).decode())
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = ""
            try:  # Twilio's error message is safe to show; it never echoes credentials
                detail = json.loads(e.read()).get("message", "")
            except Exception:
                pass
            raise TwilioError(f"Twilio returned HTTP {e.code}" + (f": {detail}" if detail else "")) from None
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            raise TwilioError(f"Twilio request failed: {type(e).__name__}") from None

    async def _api(self, method: str, path: str, data: dict[str, str] | None = None) -> dict[str, Any]:
        return await asyncio.to_thread(self._request, method, path, data)

    # ------------------------------------------------------------ media port: HTTP front door + WebSocket server
    async def ensure_server(self) -> None:
        """One public port (the one ngrok forwards). A tiny front door answers Twilio's `/twiml` HTTP request itself
        and passes everything else (the media-stream WebSocket) through to the real WebSocket server."""
        async with self._server_lock:
            if self._server is not None:
                return
            if not self.read_only:
                self._ws_server = await serve(self._handle_ws, "127.0.0.1", 0, max_size=2**20)
                self._ws_port = self._ws_server.sockets[0].getsockname()[1]
            self._server = await asyncio.start_server(self._front_door, "0.0.0.0", self.port)
            self.activity.record("telephony", "voice_session", f"Twilio webhook listening on port {self.port}")

    async def _front_door(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 10)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            writer.close()
            return
        parts = head.split(b"\r\n", 1)[0].decode("latin-1").split(" ")
        method, target = parts[0], (parts[1] if len(parts) > 1 else "")
        parsed = urllib.parse.urlsplit(target)
        if parsed.path == TWIML_PATH and method in ("GET", "POST"):
            await self._answer_twiml(reader, writer, head, parsed.query)
            return
        if self.read_only:
            writer.close()
            return
        try:  # not ours: hand the connection, including the bytes already read, to the WebSocket server
            up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self._ws_port)
        except OSError:
            writer.close()
            return
        up_writer.write(head)
        await up_writer.drain()
        await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))

    async def _answer_twiml(self, reader, writer, head: bytes, query: str) -> None:
        """`/twiml?call_id=...`: the TwiML that connects the call to our media stream.

        Twilio trial accounts reject inline `Twiml` and `Method` ("limited parameter access") but accept a plain `Url`,
        which Twilio then POSTs to. The call_id is one-use, so a guessed or replayed id gets a 404.
        """
        try:
            m = re.search(rb"(?i)\r\ncontent-length:\s*(\d+)", head)
            if m and int(m.group(1)):
                await asyncio.wait_for(reader.readexactly(min(int(m.group(1)), 65536)), 10)  # discard Twilio's form body
            call_id = (urllib.parse.parse_qs(query).get("call_id") or [""])[0]
            pending = self._pending.get(call_id)
            if call_id in self._announcements and call_id not in self._announced:
                self._announced.add(call_id)
                status, body = "200 OK", spoken_twiml(self._announcements[call_id]).encode()
            elif pending is None or pending.claimed:
                status, body = "404 Not Found", b"Not found\n"
            else:
                status, body = "200 OK", twiml_for(self.ws_url, call_id).encode()
            writer.write(f"HTTP/1.1 {status}\r\nContent-Type: text/xml\r\nContent-Length: {len(body)}\r\n"
                         f"Connection: close\r\n\r\n".encode() + body)
            await writer.drain()
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def aclose(self) -> None:
        for server in (self._server, self._ws_server):
            if server is not None:
                server.close()
                await server.wait_closed()
        self._server = self._ws_server = None

    async def _handle_ws(self, ws: ServerConnection) -> None:
        pending: _Pending | None = None
        try:
            async for raw in ws:
                msg = json.loads(raw)
                if msg.get("event") == "start":
                    call_id = (msg.get("start", {}).get("customParameters") or {}).get("call_id", "")
                    pending = self._pending.get(call_id)
                    if pending is None or pending.claimed:  # unknown or reused token: drop the connection
                        await ws.close(code=1008)
                        return
                    pending.claimed = True
                    result = await self._bridge(ws, msg["start"]["streamSid"], call_id, pending, first=msg)
                    if not pending.done.done():
                        pending.done.set_result(result)
                    return
        except Exception as e:
            self.activity.record("telephony", "error", f"media stream failed: {type(e).__name__}")
            if pending is not None and not pending.done.done():
                pending.done.set_result("failed")

    async def _bridge(self, ws: ServerConnection, stream_sid: str, call_id: str, pending: _Pending, first: dict) -> CallOutcome:
        pending.connected.set()
        entity = {"call_id": call_id}
        conv = None if self.passthrough else PhoneAudioConverter()
        try:
            call = await pending.start()
        except Exception as e:  # e.g. the voice backend is down: don't leave the employee on a silent line
            self.activity.record("telephony", "error", f"could not start the voice session: {type(e).__name__}", entity=entity)
            await self._hangup(first.get("start", {}).get("callSid"))
            await ws.close()
            return "failed"
        marks: asyncio.Queue[str] = asyncio.Queue()

        async def send(event: dict) -> None:
            await ws.send(json.dumps({**event, "streamSid": stream_sid}))

        async def to_phone() -> None:  # voice backend -> caller
            async for chunk in call.audio_out():
                payload = chunk if conv is None else conv.to_phone(chunk)
                if payload:
                    await send({"event": "media", "media": {"payload": base64.b64encode(payload).decode()}})

        async def from_phone() -> None:  # caller -> voice backend
            async for raw in ws:
                msg = json.loads(raw)
                ev = msg.get("event")
                if ev == "media":
                    audio = base64.b64decode(msg["media"]["payload"])
                    await call.send_audio(audio if conv is None else conv.to_backend(audio))
                elif ev == "mark":
                    marks.put_nowait(msg.get("mark", {}).get("name", ""))
                elif ev == "stop":
                    return

        loop = asyncio.get_running_loop()
        # Barge-in: clear what Twilio has buffered so the employee can interrupt.
        call.on_speech_started = lambda: loop.create_task(send({"event": "clear"}))
        tasks = [asyncio.create_task(to_phone()), asyncio.create_task(from_phone())]
        outcome: CallOutcome = "completed"
        try:
            await call.start_conversation()
            finished = asyncio.create_task(call.finished.wait())
            hung_up = asyncio.create_task(asyncio.sleep(self.s.call_max_minutes * 60))
            done, _ = await asyncio.wait([finished, hung_up, tasks[1]], return_when=asyncio.FIRST_COMPLETED)
            if hung_up in done:
                self.activity.record("telephony", "voice_session", f"call reached the {self.s.call_max_minutes} minute limit",
                                     entity=entity)
            elif finished in done:  # goodbye: let the audio play out before hanging up
                await send({"event": "mark", "mark": {"name": "goodbye"}})
                try:
                    await asyncio.wait_for(self._wait_mark(marks, "goodbye"), GOODBYE_DRAIN_S)
                except asyncio.TimeoutError:
                    pass
            finished.cancel()
            hung_up.cancel()
        except Exception as e:
            self.activity.record("telephony", "error", f"call bridge failed: {type(e).__name__}", entity=entity)
            outcome = "failed"
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await call.end()
            await self._hangup(first.get("start", {}).get("callSid"))
            try:
                await ws.close()
            except Exception:
                pass
        return outcome

    @staticmethod
    async def _wait_mark(marks: asyncio.Queue[str], name: str) -> None:
        while await marks.get() != name:
            pass

    async def _hangup(self, call_sid: str | None) -> None:
        if call_sid:
            try:
                await self._api("POST", f"Calls/{call_sid}", {"Status": "completed"})
            except TwilioError:
                pass  # already hung up

    async def run_announcement(self, employee: Employee, call_id: str, text: str) -> CallOutcome:
        if not employee.phone:
            return "failed"
        await self.ensure_server()
        self._announcements[call_id] = text
        entity = {"call_id": call_id, "employee_id": employee.employee_id}
        sid = None
        try:
            created = await self._api("POST", "Calls", {
                "To": employee.phone, "From": self.s.twilio_from_number or "",
                "Url": f"{self.http_url}{TWIML_PATH}?call_id={urllib.parse.quote(call_id)}",
            })
            sid = created.get("sid")
            if not sid:
                return "failed"
            self.activity.record("telephony", "voice_session", f"dialing {employee.first_name} for a read-only briefing", entity=entity)
            deadline = time.monotonic() + RING_TIMEOUT_S + 60
            while time.monotonic() < deadline:
                status = (await self._api("GET", f"Calls/{sid}")).get("status")
                if status in NO_ANSWER_STATUSES:
                    return "no_answer"
                if status == "failed":
                    return "failed"
                if status == "completed":
                    return "completed" if call_id in self._announced else "failed"
                await asyncio.sleep(STATUS_POLL_S)
            await self._hangup(sid)
            return "failed" if call_id in self._announced else "no_answer"
        except TwilioError as exc:
            self.activity.record("telephony", "error", str(exc), entity=entity)
            return "failed"
        finally:
            self._announcements.pop(call_id, None)
            self._announced.discard(call_id)

    # ------------------------------------------------------------ Telephony
    async def run_call(self, employee: Employee, call_id: str, start: StartCall) -> CallOutcome:
        if not employee.phone:
            self.activity.record("telephony", "error", f"{employee.first_name} has no phone number; not calling",
                                 entity={"call_id": call_id})
            return "failed"
        await self.ensure_server()
        pending = self._pending[call_id] = _Pending(start)
        entity = {"call_id": call_id, "employee_id": employee.employee_id}
        sid = None
        try:
            # Only To/From/Url: trial accounts reject other parameters (inline Twiml, Method, ...).
            created = await self._api("POST", "Calls", {
                "To": employee.phone, "From": self.s.twilio_from_number or "",
                "Url": f"{self.http_url}{TWIML_PATH}?call_id={urllib.parse.quote(call_id)}"})
            sid = created.get("sid")
            self.activity.record("telephony", "voice_session", f"dialing {employee.first_name}", entity=entity)
            deadline = time.monotonic() + RING_TIMEOUT_S + 15
            while not pending.connected.is_set() and not pending.done.done():
                if time.monotonic() > deadline:
                    await self._hangup(sid)
                    return "no_answer"
                status = (await self._api("GET", f"Calls/{sid}")).get("status", "")
                if status in NO_ANSWER_STATUSES:
                    return "no_answer"
                if status == "failed":
                    return "failed"
                if status == "completed":  # answered, then Twilio ended it before the audio stream ever connected
                    self.activity.record(
                        "telephony", "error",
                        "the call was answered but ended before the audio stream connected. Twilio's reason is in "
                        "Console > Monitor > Logs > Errors (look for 31920/31921/12xxx)", entity=entity)
                    return "failed"
                try:
                    await asyncio.wait_for(asyncio.shield(pending.done), STATUS_POLL_S)
                except asyncio.TimeoutError:
                    pass
            return await pending.done
        except TwilioError as e:
            self.activity.record("telephony", "error", str(e), entity=entity)
            return "failed"
        finally:
            self._pending.pop(call_id, None)


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Copy bytes one way until either side closes."""
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        writer.close()
