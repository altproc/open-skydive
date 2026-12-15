import queue
import threading
from collections import deque
from dataclasses import dataclass
from types import SimpleNamespace
from typing import ClassVar

import numpy as np
import pytest
from PySide6.QtCore import Qt

from open_skydive.voice import transcription
from open_skydive.voice.microphone import SAMPLE_RATE
from open_skydive.voice.transcription import (
    Transcriber,
    TranscriptionError,
    TranscriptionFailure,
    Utterance,
    Word,
)

WAIT_S = 5
MODEL_ID = "mlx-community/parakeet-tdt-0.6b-v2"


def word(text, start_s, end_s):
    return Word(text, start_s, end_s)


def audio_of(seconds):
    return np.zeros(round(seconds * SAMPLE_RATE), dtype=np.float32)


def pcm_of(seconds):
    return np.zeros(round(seconds * SAMPLE_RATE), dtype="<i2").tobytes()


def texts(words):
    return [item.text for item in words]


class ScriptedDecoder:
    def __init__(self, *hypotheses):
        self.hypotheses = deque(hypotheses)
        self.received = []

    def __call__(self, samples):
        self.received.append(samples)
        return self.hypotheses.popleft()


def utterance_with(*hypotheses):
    decoder = ScriptedDecoder(*hypotheses)
    return Utterance(7, decoder), decoder


OPEN_THE_MENU = [word("open", 0.0, 0.4), word("the", 0.4, 0.6), word("menu", 0.6, 1.0)]


def test_the_first_decode_commits_nothing_and_keeps_every_word_uncertain():
    utterance, _ = utterance_with(OPEN_THE_MENU)

    update = utterance.listen(audio_of(1.2))

    assert update.stable == ()
    assert texts(update.uncertain) == ["open", "the", "menu"]
    assert (update.utterance_id, update.revision, update.final) == (7, 1, False)


def test_two_agreeing_decodes_commit_the_shared_words():
    utterance, _ = utterance_with(OPEN_THE_MENU, [*OPEN_THE_MENU, word("now", 1.0, 1.3)])

    utterance.listen(audio_of(1.2))
    update = utterance.listen(audio_of(1.5))

    assert texts(update.stable) == ["open", "the", "menu"]
    assert texts(update.uncertain) == ["now"]
    assert update.revision == 2


def test_a_disagreeing_tail_stays_uncertain():
    utterance, _ = utterance_with(
        OPEN_THE_MENU,
        [word("open", 0.0, 0.4), word("the", 0.4, 0.6), word("men", 0.6, 0.9)],
    )

    utterance.listen(audio_of(1.2))
    update = utterance.listen(audio_of(1.5))

    assert texts(update.stable) == ["open", "the"]
    assert texts(update.uncertain) == ["men"]


def test_agreement_ignores_case_and_punctuation_and_keeps_the_newest_form():
    utterance, _ = utterance_with(
        [word("open,", 0.0, 0.4), word("the", 0.4, 0.6)],
        [word("Open.", 0.0, 0.4), word("The", 0.4, 0.6), word("menu", 0.6, 1.0)],
    )

    utterance.listen(audio_of(1.0))
    update = utterance.listen(audio_of(1.2))

    assert texts(update.stable) == ["Open.", "The"]
    assert texts(update.uncertain) == ["menu"]


def test_words_that_start_before_the_last_committed_word_ends_are_ignored():
    utterance, _ = utterance_with(
        OPEN_THE_MENU,
        OPEN_THE_MENU,
        [word("menu", 0.62, 0.95), word("please", 1.0, 1.4)],
    )

    utterance.listen(audio_of(1.2))
    utterance.listen(audio_of(1.4))
    update = utterance.listen(audio_of(1.6))

    assert texts(update.stable) == ["open", "the", "menu"]
    assert texts(update.uncertain) == ["please"]


BLUE_SENTENCE = [word("make", 1.61, 1.89), word("them", 1.89, 2.12), word("blue.", 2.12, 2.40)]


def test_the_newest_word_waits_for_a_decode_with_words_after_it():
    utterance, _ = utterance_with(
        [*BLUE_SENTENCE, word("Actually,", 2.54, 2.88)],
        [*BLUE_SENTENCE, word("actually.", 2.67, 3.17)],
        [*BLUE_SENTENCE, word("actually.", 2.67, 3.17)],
        [*BLUE_SENTENCE, word("Actually,", 2.67, 3.17), word("green.", 3.5, 3.84)],
    )

    utterance.listen(audio_of(2.88))
    cut = utterance.listen(audio_of(3.18))
    repeated = utterance.listen(audio_of(3.42))
    followed = utterance.listen(audio_of(4.08))

    assert texts(cut.stable) == ["make", "them", "blue."]
    assert texts(cut.uncertain) == ["actually."]
    assert texts(repeated.uncertain) == ["actually."]
    assert texts(followed.stable) == ["make", "them", "blue.", "Actually,"]
    assert texts(followed.uncertain) == ["green."]


def test_a_committed_word_is_found_by_its_text_when_its_times_drift():
    utterance, _ = utterance_with(
        [word("Draw", 0.04, 0.30), word("the", 0.30, 0.40)],
        [word("Draw", 0.04, 0.37), word("three.", 0.37, 0.61)],
        [
            word("Draw", 0.04, 0.25),
            word("three", 0.25, 0.56),
            word("rectangles", 0.56, 1.25),
            word("make", 1.25, 1.46),
        ],
        [
            word("Draw", 0.04, 0.20),
            word("three", 0.20, 0.45),
            word("rectangles", 0.45, 0.95),
            word("make", 0.95, 1.15),
            word("them", 1.15, 1.35),
        ],
    )

    utterance.listen(audio_of(0.3))
    utterance.listen(audio_of(0.6))
    utterance.listen(audio_of(1.5))
    update = utterance.listen(audio_of(1.8))

    assert texts(update.stable) == ["Draw", "three", "rectangles", "make"]
    assert texts(update.uncertain) == ["them"]


def test_every_decode_gives_an_update_with_the_audio_it_heard():
    utterance, _ = utterance_with(OPEN_THE_MENU, OPEN_THE_MENU, OPEN_THE_MENU)

    first = utterance.listen(audio_of(1.2))
    second = utterance.listen(audio_of(1.41))
    third = utterance.listen(audio_of(1.62))

    assert [update.revision for update in (first, second, third)] == [1, 2, 3]
    assert [update.heard_s for update in (first, second, third)] == [1.2, 1.41, 1.62]
    assert texts(third.stable) == ["open", "the"]


def test_the_final_update_heard_the_whole_utterance():
    utterance, _ = utterance_with(OPEN_THE_MENU)

    update = utterance.finish(audio_of(1.32))

    assert update.heard_s == 1.32


def test_a_phrase_spoken_twice_at_different_times_is_kept_twice():
    first = [word("open", 0.0, 0.4), word("menu", 0.4, 0.8)]
    second = [*first, word("open", 3.0, 3.4), word("menu", 3.4, 3.8)]
    followed = [*second, word("now", 3.9, 4.2)]
    utterance, _ = utterance_with(first, second, followed)

    utterance.listen(audio_of(1.0))
    utterance.listen(audio_of(4.0))
    update = utterance.listen(audio_of(4.3))

    assert texts(update.stable) == ["open", "menu", "open", "menu"]


def test_a_phrase_repeated_right_after_itself_is_kept_twice():
    first = [word("make", 0.0, 0.3), word("it", 0.3, 0.5), word("blue.", 0.5, 0.9)]
    second = [word("make", 1.1, 1.4), word("it", 1.4, 1.6), word("blue.", 1.6, 2.0)]
    utterance, _ = utterance_with(
        first,
        [*first, word("make", 1.1, 1.4)],
        [*first, *second, word("now", 2.1, 2.4)],
        [*first, *second, word("now", 2.1, 2.4), word("please", 2.4, 2.8)],
    )

    utterance.listen(audio_of(0.9))
    utterance.listen(audio_of(1.4))
    utterance.listen(audio_of(2.4))
    update = utterance.listen(audio_of(2.8))

    assert texts(update.stable) == ["make", "it", "blue.", "make", "it", "blue.", "now"]


def committed_sentence_utterance(*later_hypotheses):
    sentence = [
        word("Open", 0.0, 0.4),
        word("menu.", 0.4, 0.9),
        word("Then", 6.0, 6.3),
        word("click", 6.3, 6.8),
    ]
    return utterance_with(sentence, [*sentence, word("here", 6.8, 7.2)], *later_hypotheses)


def test_a_long_buffer_trims_at_the_end_of_the_last_committed_sentence():
    utterance, decoder = committed_sentence_utterance([word("click", 0.0, 0.5)])

    utterance.listen(audio_of(7.0))
    utterance.listen(audio_of(16.5))
    utterance.listen(audio_of(17.0))

    assert decoder.received[2].shape[0] == len(audio_of(17.0)) - round(0.9 * SAMPLE_RATE)


def test_the_decode_after_a_trim_shifts_word_times_back_to_utterance_time():
    after_trim = [word("click", 5.4, 5.9), word("here", 5.9, 6.3), word("now", 6.3, 6.6)]
    utterance, _ = committed_sentence_utterance(after_trim)

    utterance.listen(audio_of(7.0))
    utterance.listen(audio_of(16.5))
    update = utterance.listen(audio_of(17.0))

    assert [(item.text, item.start_s, item.end_s) for item in update.stable[-2:]] == [
        ("click", 6.3, 6.8),
        ("here", pytest.approx(6.8), pytest.approx(7.2)),
    ]
    assert [(item.text, item.start_s, item.end_s) for item in update.uncertain] == [
        ("now", pytest.approx(7.2), pytest.approx(7.5)),
    ]


RUN_ON = [word("open", 0.0, 0.5), word("the", 0.5, 0.8), word("menu", 8.0, 8.6)]
RUN_ON_FOLLOWED = [*RUN_ON, word("now", 8.7, 9.0)]


def test_without_a_sentence_end_the_trim_goes_to_the_last_committed_word_end():
    utterance, decoder = utterance_with(RUN_ON, RUN_ON_FOLLOWED, [word("menu", 0.0, 0.4)])

    utterance.listen(audio_of(9.0))
    utterance.listen(audio_of(16.0))
    utterance.listen(audio_of(16.5))

    assert decoder.received[2].shape[0] == len(audio_of(16.5)) - round(8.6 * SAMPLE_RATE)


def test_the_trim_never_moves_into_uncommitted_words():
    utterance, decoder = committed_sentence_utterance(
        [word("click", 0.0, 0.5), word("here", 0.5, 0.9)]
    )

    utterance.listen(audio_of(7.0))
    update = utterance.listen(audio_of(16.5))
    utterance.listen(audio_of(17.0))

    assert texts(update.stable) == ["Open", "menu.", "Then", "click"]
    assert texts(update.uncertain) == ["here"]
    assert decoder.received[2].shape[0] == len(audio_of(17.0)) - round(0.9 * SAMPLE_RATE)


def test_a_short_buffer_is_decoded_whole():
    utterance, decoder = committed_sentence_utterance(OPEN_THE_MENU)

    utterance.listen(audio_of(7.0))
    utterance.listen(audio_of(7.5))
    utterance.listen(audio_of(8.0))

    assert [len(samples) for samples in decoder.received] == [
        len(audio_of(7.0)),
        len(audio_of(7.5)),
        len(audio_of(8.0)),
    ]


def trimmed_run_on_utterance(*later_hypotheses):
    utterance, decoder = utterance_with(RUN_ON, RUN_ON_FOLLOWED, *later_hypotheses)
    utterance.listen(audio_of(9.0))
    utterance.listen(audio_of(16.0))
    return utterance, decoder


def test_a_word_repeated_at_the_trim_boundary_is_dropped():
    utterance, _ = trimmed_run_on_utterance(
        [word("menu", 0.0, 0.4), word("now", 0.4, 0.8), word("please", 0.8, 1.2)]
    )

    update = utterance.listen(audio_of(16.5))

    assert texts(update.stable) == ["open", "the", "menu", "now"]
    assert texts(update.uncertain) == ["please"]


def test_several_words_repeated_at_the_trim_boundary_are_dropped():
    utterance, _ = trimmed_run_on_utterance(
        [
            word("the", 0.0, 0.1),
            word("menu", 0.1, 0.4),
            word("now", 0.4, 0.8),
            word("please", 0.8, 1.2),
        ]
    )

    update = utterance.listen(audio_of(16.5))

    assert texts(update.stable) == ["open", "the", "menu", "now"]
    assert texts(update.uncertain) == ["please"]


def test_a_committed_word_with_shifted_times_is_not_committed_again():
    utterance, _ = utterance_with(
        OPEN_THE_MENU,
        OPEN_THE_MENU,
        [*OPEN_THE_MENU[:2], word("menu", 0.95, 1.3), word("now", 1.3, 1.6)],
    )

    utterance.listen(audio_of(1.2))
    utterance.listen(audio_of(1.4))
    update = utterance.listen(audio_of(1.6))

    assert texts(update.stable) == ["open", "the", "menu"]
    assert texts(update.uncertain) == ["now"]


def test_a_word_far_from_the_trim_boundary_is_not_a_repeat():
    utterance, _ = trimmed_run_on_utterance([word("menu", 2.0, 2.4)])

    update = utterance.listen(audio_of(16.5))

    assert texts(update.uncertain) == ["menu"]


def test_the_final_commits_every_remaining_word_and_keeps_committed_words():
    utterance, _ = utterance_with(
        OPEN_THE_MENU,
        [*OPEN_THE_MENU, word("now", 1.0, 1.3)],
        [word("completely", 0.0, 0.5), word("different", 0.5, 1.0), word("now", 1.0, 1.3)],
    )

    utterance.listen(audio_of(1.2))
    utterance.listen(audio_of(1.5))
    update = utterance.finish(audio_of(1.6))

    assert update.final is True
    assert texts(update.stable) == ["open", "the", "menu", "now"]
    assert update.uncertain == ()
    assert update.revision == 3


def test_the_final_decodes_only_the_audio_after_the_trim_point():
    utterance, decoder = trimmed_run_on_utterance([word("menu", 0.0, 0.4), word("now", 0.4, 0.8)])

    update = utterance.finish(audio_of(17.0))

    assert decoder.received[2].shape[0] == len(audio_of(17.0)) - round(8.6 * SAMPLE_RATE)
    assert texts(update.stable) == ["open", "the", "menu", "now"]


def test_the_final_without_words_is_still_emitted():
    utterance, _ = utterance_with([])

    update = utterance.finish(audio_of(1.0))

    assert (update.stable, update.uncertain, update.final) == ((), (), True)
    assert update.revision == 1


def test_the_final_of_an_empty_tail_is_emitted_without_decoding():
    utterance, decoder = utterance_with()

    update = utterance.finish(audio_of(0))

    assert update.final is True
    assert decoder.received == []


@dataclass(frozen=True)
class FakeToken:
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class FakeSentence:
    tokens: list


@dataclass(frozen=True)
class FakeResult:
    sentences: list


def segments_of(*words):
    return [FakeToken(f" {text}", start, end) for text, start, end in words]


class FakeModel:
    instances: ClassVar[list] = []

    def __init__(self, model):
        self.model = model
        self.thread = threading.current_thread()
        self.preprocessor_config = None
        self.calls = []
        self.script = deque()
        self.failure = None
        self.gate = None
        self.entered = threading.Event()
        FakeModel.instances.append(self)

    def generate(self, mel):
        self.calls.append(mel)
        self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(timeout=WAIT_S)
        if self.failure is not None:
            raise self.failure
        tokens = (
            self.script.popleft()
            if self.script
            else segments_of(("open", 0.0, 0.4), ("menu", 0.4, 0.8))
        )
        return [FakeResult([FakeSentence(tokens)])]

    def block(self):
        self.gate = threading.Event()
        self.entered.clear()

    def release(self):
        self.gate.set()


@pytest.fixture(autouse=True)
def fake_model(monkeypatch):
    FakeModel.instances = []
    monkeypatch.setattr(transcription, "from_pretrained", FakeModel)
    monkeypatch.setattr(transcription, "get_logmel", lambda audio, config: np.array(audio))
    if transcription.mx is None:
        monkeypatch.setattr(transcription, "mx", SimpleNamespace(array=lambda x: x))
    monkeypatch.setattr(
        transcription,
        "make_decoder",
        lambda model_id, **kwargs: transcription.ParakeetDecoder(model_id),
    )
    return FakeModel


class Collector:
    def __init__(self, transcriber):
        self.events = queue.Queue()
        transcriber.updated.connect(
            lambda update: self.events.put(("updated", update)), Qt.ConnectionType.DirectConnection
        )
        transcriber.failed.connect(
            lambda failure: self.events.put(("failed", failure)), Qt.ConnectionType.DirectConnection
        )

    def next(self):
        return self.events.get(timeout=WAIT_S)

    def is_empty(self):
        return self.events.empty()


@pytest.fixture
def transcriber():
    created = []

    def make():
        instance = Transcriber(MODEL_ID)
        created.append(instance)
        return instance, FakeModel.instances[-1], Collector(instance)

    yield make
    for instance in created:
        instance.close()


def test_the_model_loads_on_the_worker_thread_that_decodes(transcriber):
    instance, model, _ = transcriber()

    assert model.model == MODEL_ID
    assert model.thread is instance._worker


def test_a_model_that_fails_to_load_fails_the_constructor(monkeypatch):
    def broken(model_id):
        raise OSError(f"no such model {model_id}")

    monkeypatch.setattr(transcription, "from_pretrained", broken)

    with pytest.raises(OSError, match="no such model"):
        Transcriber(MODEL_ID)


def test_one_model_serves_every_utterance(transcriber):
    instance, model, events = transcriber()

    instance.listen(1, pcm_of(1.0))
    events.next()
    instance.listen(2, pcm_of(1.0))
    events.next()

    assert len(FakeModel.instances) == 1
    assert len(model.calls) == 2


def test_samples_reach_the_model_as_float32_in_unit_range(transcriber):
    instance, model, events = transcriber()
    pcm = np.array([0, 16384, -32768, 32767], dtype="<i2").tobytes()

    instance.listen(1, pcm)
    events.next()

    assert model.calls[0].dtype == np.float32
    np.testing.assert_allclose(model.calls[0], [0.0, 0.5, -1.0, 32767 / 32768])


def test_sub_word_tokens_and_punctuation_join_into_words(transcriber):
    instance, model, events = transcriber()
    model.script.append(
        [
            FakeToken(" D", 0.0, 0.16),
            FakeToken("ra", 0.16, 0.24),
            FakeToken("w", 0.24, 0.4),
            FakeToken(" three", 0.4, 0.48),
            FakeToken(".", 0.64, 0.8),
        ]
    )

    instance.finish(1, pcm_of(1.0))
    _, update = events.next()

    assert [(item.text, item.start_s, item.end_s) for item in update.stable] == [
        ("Draw", pytest.approx(0.0), pytest.approx(0.4)),
        ("three.", pytest.approx(0.4), pytest.approx(0.8)),
    ]


def test_tokens_become_words_with_times_in_seconds(transcriber):
    instance, model, events = transcriber()
    model.script.append(segments_of(("open", 0.12, 0.4), ("the", 0.4, 0.55)))

    instance.listen(1, pcm_of(1.0))
    kind, update = events.next()

    assert kind == "updated"
    assert [(item.text, item.start_s, item.end_s) for item in update.uncertain] == [
        ("open", pytest.approx(0.12), pytest.approx(0.4)),
        ("the", pytest.approx(0.4), pytest.approx(0.55)),
    ]


def test_blank_tokens_are_skipped(transcriber):
    instance, model, events = transcriber()
    model.script.append(
        [FakeToken(" ", 0.0, 0.1), FakeToken(" go", 0.1, 0.4), FakeToken(" ", 0.4, 0.5)]
    )

    instance.finish(1, pcm_of(1.0))
    _, update = events.next()

    assert texts(update.stable) == ["go"]


def test_a_final_publishes_its_words_as_stable(transcriber):
    instance, _, events = transcriber()

    instance.finish(1, pcm_of(1.0))
    kind, update = events.next()

    assert kind == "updated"
    assert update.final is True
    assert texts(update.stable) == ["open", "menu"]


def test_finals_run_before_waiting_snapshots(transcriber):
    instance, model, events = transcriber()
    model.block()
    instance.listen(1, pcm_of(1.0))
    assert model.entered.wait(WAIT_S)

    instance.listen(2, pcm_of(2.0))
    instance.finish(3, pcm_of(3.0))
    instance.finish(4, pcm_of(4.0))
    model.release()
    for _ in range(4):
        events.next()

    assert [len(call) / SAMPLE_RATE for call in model.calls] == [1.0, 3.0, 4.0, 2.0]


def test_the_newest_snapshot_replaces_a_waiting_one(transcriber):
    instance, model, events = transcriber()
    model.block()
    instance.listen(1, pcm_of(1.0))
    assert model.entered.wait(WAIT_S)

    instance.listen(2, pcm_of(2.0))
    instance.listen(2, pcm_of(2.5))
    model.release()
    events.next()
    events.next()

    assert [len(call) / SAMPLE_RATE for call in model.calls] == [1.0, 2.5]


def test_a_waiting_snapshot_of_a_finished_utterance_is_dropped(transcriber):
    instance, model, events = transcriber()
    model.block()
    instance.listen(1, pcm_of(1.0))
    assert model.entered.wait(WAIT_S)

    instance.listen(2, pcm_of(2.0))
    instance.finish(2, pcm_of(2.5))
    model.release()
    events.next()
    _, update = events.next()

    assert update.final is True
    assert [len(call) / SAMPLE_RATE for call in model.calls] == [1.0, 2.5]


def test_a_snapshot_after_the_final_is_dropped(transcriber):
    instance, model, events = transcriber()
    instance.finish(1, pcm_of(1.0))
    events.next()

    instance.listen(1, pcm_of(2.0))
    instance.listen(2, pcm_of(3.0))
    _, update = events.next()

    assert update.utterance_id == 2
    assert len(model.calls) == 2


def test_discard_drops_waiting_work_and_the_running_result(transcriber):
    instance, model, events = transcriber()
    model.block()
    instance.listen(1, pcm_of(1.0))
    assert model.entered.wait(WAIT_S)
    instance.listen(2, pcm_of(2.0))
    instance.finish(3, pcm_of(3.0))

    instance.discard()
    model.release()
    instance.listen(4, pcm_of(4.0))
    _, update = events.next()

    assert update.utterance_id == 4
    assert [len(call) / SAMPLE_RATE for call in model.calls] == [1.0, 4.0]
    assert events.is_empty()


def test_discard_drops_the_agreement_state_of_an_utterance(transcriber):
    instance, _, events = transcriber()
    instance.listen(1, pcm_of(1.0))
    events.next()

    instance.discard()
    instance.listen(1, pcm_of(1.0))
    _, update = events.next()

    assert update.revision == 1
    assert update.stable == ()


def test_discard_lets_a_finished_utterance_id_listen_again(transcriber):
    instance, _, events = transcriber()
    instance.finish(1, pcm_of(1.0))
    events.next()

    instance.discard()
    instance.listen(1, pcm_of(1.0))
    _, update = events.next()

    assert update.final is False


def test_a_model_failure_emits_failed_and_the_worker_keeps_running(transcriber):
    instance, model, events = transcriber()
    instance.listen(1, pcm_of(1.0))
    events.next()
    model.failure = RuntimeError("out of memory")

    instance.listen(1, pcm_of(1.2))
    kind, failure = events.next()
    model.failure = None
    instance.listen(1, pcm_of(1.4))
    _, update = events.next()

    assert kind == "failed"
    assert failure.utterance_id == 1
    assert failure.final is False
    assert "out of memory" in failure.text
    assert update.revision == 1


def test_a_failed_final_emits_failed_and_no_final(transcriber):
    instance, model, events = transcriber()
    model.failure = RuntimeError("out of memory")

    instance.finish(1, pcm_of(1.0))
    kind, failure = events.next()
    model.failure = None
    instance.listen(2, pcm_of(1.0))
    _, update = events.next()

    assert kind == "failed"
    assert failure == TranscriptionFailure(1, True, failure.text)
    assert update.utterance_id == 2


def test_a_half_sample_is_rejected_before_it_is_queued(transcriber):
    instance, model, _ = transcriber()

    with pytest.raises(TranscriptionError, match="odd"):
        instance.listen(1, b"\x01\x00\x02")
    with pytest.raises(TranscriptionError, match="odd"):
        instance.finish(1, b"\x01\x00\x02")

    assert model.calls == []


def test_close_stops_and_joins_the_worker(transcriber):
    instance, _, _ = transcriber()
    worker = instance._worker

    instance.close()

    assert not worker.is_alive()


def test_signals_come_from_the_worker_thread(transcriber):
    instance, _, _ = transcriber()
    threads = []
    done = threading.Event()

    def record(update):
        threads.append(threading.current_thread())
        done.set()

    instance.updated.connect(record, Qt.ConnectionType.DirectConnection)
    instance.listen(1, pcm_of(1.0))
    assert done.wait(WAIT_S)

    assert threads == [instance._worker]


def test_transcription_writes_no_files(transcriber, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    instance, _, events = transcriber()

    instance.finish(1, pcm_of(1.0))
    events.next()

    assert list(tmp_path.iterdir()) == []


def test_faster_whisper_decoder_extracts_timed_words(monkeypatch):
    calls = []

    class FakeWhisper:
        def __init__(self, model_id, *, device, compute_type):
            calls.append((model_id, device, compute_type))

        def transcribe(self, samples, **kwargs):
            segment = SimpleNamespace(
                words=[
                    SimpleNamespace(word=" привет", start=0.1, end=0.5),
                    SimpleNamespace(word="   ", start=0.5, end=0.6),
                    SimpleNamespace(word=" мир", start=0.6, end=1.0),
                ]
            )
            return [segment], None

    monkeypatch.setattr(transcription, "WhisperModel", FakeWhisper)
    monkeypatch.setattr(transcription, "has_cuda_runtime", lambda: False)

    decoder = transcription.FasterWhisperDecoder("small", device="auto", language="ru")
    words = decoder(np.zeros(1600, dtype=np.float32))

    assert calls == [("small", "cpu", "int8")]
    assert words == [Word("привет", 0.1, 0.5), Word("мир", 0.6, 1.0)]


def test_faster_whisper_decoder_wraps_inference_failures(monkeypatch):
    class BrokenWhisper:
        def __init__(self, model_id, *, device, compute_type):
            pass

        def transcribe(self, samples, **kwargs):
            raise RuntimeError("boom")

    monkeypatch.setattr(transcription, "WhisperModel", BrokenWhisper)
    monkeypatch.setattr(transcription, "has_cuda_runtime", lambda: False)

    decoder = transcription.FasterWhisperDecoder("small", device="cpu")
    with pytest.raises(transcription.TranscriptionError, match="Whisper inference failed: boom"):
        decoder(np.zeros(1600, dtype=np.float32))
