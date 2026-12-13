"""Voice (hub/voice) with fakes: no mic, no network, no API keys."""

import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from hub.behaviour import Behaviour
from hub.config import parse_quiet_hours
from hub.motion_stub import StubMotionController
from hub.state import HubState
from hub.voice.audio import FRAME_BYTES, Segmenter, rms_level
from hub.voice.brain import Brain, SentenceSplitter, validate_tool_input
from hub.voice.session import VoiceSession
from hub.voice.wake import match_wake

from .conftest import H


# -- pure helpers ------------------------------------------------------------------------
@pytest.mark.parametrize("text,found,rest", [
    ("Juno, turn sideways please.", True, "turn sideways please"),
    ("hey june oh", True, ""),            # whisper splits the name
    ("Junot what time is it?", True, "what time is it"),
    ("I went to the shop in June", False, ""),
    ("", False, ""),
])
def test_match_wake(text, found, rest):
    assert match_wake(text, ["juno"]) == (found, rest)


def test_sentence_splitter_streams_whole_sentences():
    sp = SentenceSplitter()
    out = []
    for piece in ["Oh! ", "That is a ", "great question, honestly. And I", " love it. Bye"]:
        out += sp.feed(piece)
    out += sp.flush()
    # "And I love it." is short, so it rides along with what follows (no choppy TTS pause)
    assert out == ["Oh!", "That is a great question, honestly.", "And I love it. Bye"]


def test_sentence_splitter_strips_markdown():
    sp = SentenceSplitter()
    assert sp.feed("**Hello** there, see https://x.y/z now. ") == ["Hello there, see a link now."]


def test_segmenter_cuts_on_silence():
    seg = Segmenter(is_speech=lambda f: f[0] == 1, end_silence_s=0.3, max_s=5)
    speech, silence = bytes([1]) * FRAME_BYTES, bytes(FRAME_BYTES)
    got = [seg.feed(silence) for _ in range(5)]
    got += [seg.feed(speech) for _ in range(20)]
    got += [seg.feed(silence) for _ in range(10)]
    utts = [g for g in got if g]
    assert len(utts) == 1
    frames = len(utts[0]) // FRAME_BYTES
    assert 20 <= frames <= 30                      # the speech, a little pre-roll and tail
    assert not seg.active


def test_rms_level_range():
    assert rms_level(bytes(960)) == 0.0
    loud = (8000).to_bytes(2, "little", signed=True) * 480
    assert 0.5 < rms_level(loud) <= 1.0


def test_quiet_hours_parse():
    assert parse_quiet_hours("23:00-08:00") == (1380, 480)
    assert parse_quiet_hours("nonsense") is None
    assert parse_quiet_hours("") is None


def test_validate_tool_input():
    assert validate_tool_input("gesture", {"name": "nod"}) is None
    assert validate_tool_input("gesture", {"name": "open_gripper"})
    assert validate_tool_input("show_card", {"title": "a"})
    assert validate_tool_input("release_arm", {})


# -- fake Claude ---------------------------------------------------------------------------
def text_block(t):
    return NS(type="text", text=t)


def tool_block(name, inp, id_="tu_1"):
    return NS(type="tool_use", name=name, input=inp, id=id_)


class FakeStream:
    def __init__(self, texts, message):
        self.texts, self.message = texts, message

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def __aiter__(self):
        async def gen():
            for t in self.texts:
                yield NS(type="text", text=t)
        return gen()

    async def get_final_message(self):
        return self.message


class FakeClaude:
    """Scripted turns: each is (streamed text pieces, content blocks, stop_reason)."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.requests = []
        self.beta = NS(messages=NS(stream=self._stream))

    def _stream(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=lambda o: vars(o))))
        texts, content, stop = self.turns.pop(0)
        return FakeStream(texts, NS(content=content, stop_reason=stop))


class FakeBody:
    def __init__(self):
        self.calls = []

    async def act(self, name, args):
        self.calls.append((name, args))
        return "ok"


async def collect(agen):
    return [s async for s in agen]


async def test_brain_streams_sentences_and_runs_tools():
    claude = FakeClaude([
        (["Ooh, sideways? ", "Coming right up."],
         [text_block("Ooh, sideways? Coming right up."), tool_block("set_orientation", {"value": "landscape_left"})],
         "tool_use"),
        (["There we go!"], [text_block("There we go!")], "end_turn"),
    ])
    body = FakeBody()
    brain = Brain(body, client=claude, name="Juno")
    said = await collect(brain.reply("turn sideways"))
    assert said == ["Ooh, sideways?", "Coming right up.", "There we go!"]
    assert body.calls == [("set_orientation", {"value": "landscape_left"})]
    # request shape: model, tools, fallbacks, the tool result sent back in one user turn
    first, second = claude.requests
    assert first["model"] == "claude-opus-5-5" and first["fallbacks"] == "default"
    assert "Juno" in first["system"]
    assert second["messages"][-1]["content"][0] == {"type": "tool_result", "tool_use_id": "tu_1", "content": "ok"}
    assert second["messages"][0]["content"].endswith("turn sideways")


async def test_brain_rejects_bad_tool_input_without_acting():
    claude = FakeClaude([
        ([], [tool_block("gesture", {"name": "open_gripper"})], "tool_use"),
        (["Fine."], [text_block("Fine.")], "end_turn"),
    ])
    body = FakeBody()
    said = await collect(Brain(body, client=claude).reply("open"))
    assert body.calls == [] and said == ["Fine."]
    result = claude.requests[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True


async def test_brain_refusal_says_something():
    claude = FakeClaude([([], [], "refusal")])
    said = await collect(Brain(FakeBody(), client=claude).reply("x"))
    assert len(said) == 1


# -- the session ---------------------------------------------------------------------------
class FakeClient:
    def __init__(self):
        self.closed = False
        self.msgs = []

    async def send_str(self, data):
        self.msgs.append(json.loads(data))

    def of(self, mtype):
        return [m for m in self.msgs if m["type"] == mtype]


class FakeTTS:
    async def synth(self, text):
        yield text.encode()


class FakeSpeaker:
    def __init__(self):
        self.said, self.stopped = [], False

    async def play(self, chunks, on_level=None):
        async for c in chunks:
            self.said.append(c.decode())
            if on_level:
                await on_level(0.7)
                await on_level(0.0)

    def close(self):
        pass


class FakeSTT:
    def __init__(self, text):
        self.text, self.calls = text, 0

    async def transcribe(self, pcm):
        self.calls += 1
        return self.text


class FakeWake:
    def __init__(self, text):
        self.text = text

    async def transcribe(self, pcm):
        return self.text


class ScriptBrain:
    def __init__(self, lines, body=None, acts=()):
        self.lines, self.body, self.acts, self.heard = lines, body, acts, []

    async def reply(self, text):
        self.heard.append(text)
        for name, args in self.acts:
            await self.body.act(name, args)
        for line in self.lines:
            yield line

    def reset(self):
        pass


@pytest.fixture
async def vrig():
    state, stub, client = HubState(), StubMotionController(dry_run=True), FakeClient()
    state.clients.add(client)
    b = Behaviour(state, stub, idle_sleep_s=600, fault_poll_s=0, happy_hold_s=0)
    await b.start()
    yield b, state, stub, client
    await b.stop()
    await state.close()


def make_session(b, brain, stt_text="hello", wake_text=""):
    from hub.voice.session import _BodyAdapter
    if isinstance(brain, ScriptBrain):
        brain.body = _BodyAdapter(b)
    s = VoiceSession(b, brain=brain, stt=FakeSTT(stt_text), tts=FakeTTS(), speaker=FakeSpeaker(),
                     wake=FakeWake(wake_text), wake_words=["juno"], follow_up_s=8)
    b.voice = s
    return s


async def wait_turn(s):
    for _ in range(100):
        if not s.busy:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("turn did not finish")


async def test_text_turn_speaks_and_moves_through_behaviour(vrig):
    b, state, stub, client = vrig
    brain = ScriptBrain(["Hi Ishaan!", "Nodding now."], acts=[("set_face", {"expression": "happy"}),
                                                              ("gesture", {"name": "nod"})])
    s = make_session(b, brain)
    await s.on_text("hello there")
    await wait_turn(s)
    assert s.speaker.said == ["Hi Ishaan!", "Nodding now."]
    assert "wake" in stub.call_names() and "nod" in stub.call_names()   # was asleep: woke first
    assert state.expression == "listening" and s.state == "listening"   # follow-up window
    faces = [m["expression"] for m in client.of("face")]
    assert faces[:2] == ["thinking", "happy"]
    assert [m["level"] for m in client.of("mouth")][:2] == [0.7, 0.0]


async def test_wake_word_with_request_runs_it(vrig):
    b, *_ = vrig
    brain = ScriptBrain(["Sure."])
    s = make_session(b, brain, stt_text="Juno, what's the time?", wake_text="Juno what's the time")
    await s.on_utterance(b"pcm")
    await wait_turn(s)
    assert brain.heard == ["Juno, what's the time?"] and s.stt.calls == 1


async def test_wake_word_alone_acks_and_listens(vrig):
    b, *_ = vrig
    s = make_session(b, ScriptBrain([]), wake_text="Juno.")
    await s.on_utterance(b"pcm")
    assert s.speaker.said == ["Yes?"] and s.state == "listening" and s.stt.calls == 0


async def test_no_wake_word_ignored(vrig):
    b, state, stub, _ = vrig
    s = make_session(b, ScriptBrain(["x"]), wake_text="just chatting on the phone")
    await s.on_utterance(b"pcm")
    assert s.state == "idle" and s.stt.calls == 0 and stub.call_names() == []


async def test_tap_opens_listening(vrig):
    b, state, stub, _ = vrig
    s = make_session(b, ScriptBrain([]))
    await b.on_tap(0.5, 0.5)
    assert s.state == "listening" and state.expression == "listening" and "wake" in stub.call_names()


async def test_fault_latch_blocks_brain_motion(vrig):
    b, state, stub, _ = vrig
    b.fault_active, b._last_fault = True, "elbow_flex at 60 C"
    out = await b.body_act("gesture", {"name": "nod"})
    assert "fault" in out and "nod" not in stub.call_names()
    assert await b.body_act("set_face", {"expression": "sad"}) == "ok"


async def test_orientation_tool_keeps_state_in_step(vrig):
    b, state, stub, client = vrig
    await b.body_act("set_orientation", {"value": "landscape_right"})
    assert state.orientation == "landscape_right"
    assert client.of("orientation")[-1]["value"] == "landscape_right"


async def test_quiet_hours_keep_the_arm_still(vrig):
    b, state, stub, _ = vrig
    from datetime import datetime
    m = datetime.now().hour * 60 + datetime.now().minute
    b.quiet_hours = (m, (m + 2) % 1440)
    await b.on_notification(source="t", title="hi")
    assert stub.call_names() == [] and state.cards


# -- HTTP -----------------------------------------------------------------------------------
async def test_chat_needs_voice(make_client):
    client = await make_client()
    r = await client.post("/chat", json={"text": "hi"}, headers=H)
    assert r.status == 503


# -- fixes from review: goodnight, interrupts, TTS fallback, untaught real arm -------------
async def test_goodnight_stays_asleep(vrig):
    b, state, stub, client = vrig
    await b.on_tap(0.5, 0.5)                      # awake first
    s = make_session(b, ScriptBrain(["Night night!"], acts=[("go_to_sleep", {})]))
    stub.clear_calls()
    await s.on_text("goodnight")
    await wait_turn(s)
    names = stub.call_names()
    assert "sleep" in names and "wake" not in names[names.index("sleep"):]
    assert state.sleeping and state.expression == "sleeping" and s.state == "idle"


class HangingClaude(FakeClaude):
    """Round 1 asks for a tool; round 2 never finishes (we cancel it)."""

    def _stream(self, **kwargs):
        self.requests.append(json.loads(json.dumps(kwargs, default=lambda o: vars(o))))
        if len(self.requests) == 1:
            return FakeStream(["Turning! "], NS(content=[text_block("Turning!"),
                                                         tool_block("gesture", {"name": "nod"})],
                                                stop_reason="tool_use"))
        return HangStream()


class HangStream(FakeStream):
    def __init__(self):
        pass

    def __aiter__(self):
        async def gen():
            await asyncio.sleep(3600)
            yield NS(type="text", text="never")
        return gen()


async def test_interrupted_turn_leaves_no_dangling_tool_use():
    claude = HangingClaude([])
    brain = Brain(FakeBody(), client=claude)
    brain.messages = [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "ok"}]

    async def run():
        async for _ in brain.reply("nod please"):
            pass
    task = asyncio.create_task(run())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert brain.messages == [{"role": "user", "content": "earlier"}, {"role": "assistant", "content": "ok"}]


class BrokenTTS:
    async def synth(self, text):
        raise RuntimeError("model shut down")
        yield b""


async def test_tts_falls_back_to_say(vrig):
    b, *_ = vrig
    s = make_session(b, ScriptBrain(["One.", "Two."]))
    s.tts, s.fallback_tts = BrokenTTS(), FakeTTS()
    await s.on_text("hi")
    await wait_turn(s)
    assert s.speaker.said == ["One.", "Two."] and s.tts is s.fallback_tts


async def test_untaught_real_arm_refuses_brain_moves(vrig):
    b, state, stub, _ = vrig
    stub.readiness = lambda: {"real": True, "home": False, "sleep": False, "orientation": False}
    out = await b.body_act("look", {"direction": "left"})
    assert "taught" in out and stub.call_names() == [] and state.sleeping
    await b.on_wake_word()
    assert stub.call_names() == [] and state.sleeping   # no pretend wake


# -- face tracking -> eyes + arm --------------------------------------------------------------
async def test_tracking_moves_eyes_and_arm_when_awake(vrig):
    b, state, stub, client = vrig
    await b.on_user_look(0.5, 0.2, True)
    assert stub.call_names() == []                 # asleep: nothing at all
    await b.on_wake_word()
    await state.set_face("neutral")               # VoiceSession sets "listening" right after
    stub.clear_calls()
    await b.on_user_look(0.5, 0.2, True)
    assert client.of("face")[-1]["look"] == {"x": 0.5, "y": 0.2}
    name, args, _ = stub.calls[-1]
    assert name == "look_at" and args[0] > 0 and args[1] > 0


async def test_tracking_keeps_arm_still_when_faulted_or_untaught(vrig):
    b, state, stub, client = vrig
    await b.on_wake_word()
    await state.set_face("neutral")               # VoiceSession sets "listening" right after
    stub.clear_calls()
    b.fault_active = True
    await b.on_user_look(0.5, 0.0, True)
    b.fault_active = False
    stub.readiness = lambda: {"real": True, "home": False, "sleep": False, "orientation": False}
    await b.on_user_look(-0.5, 0.0, True)
    assert "look_at" not in stub.call_names()
    assert client.of("face")[-1]["look"] == {"x": -0.5, "y": 0.0}   # the eyes still follow
