import logging
import re
import sys
import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

import numpy as np
from PySide6.QtCore import QObject, Signal

from open_skydive.voice.microphone import SAMPLE_RATE

if sys.platform == "darwin":
    import mlx.core as mx
    from parakeet_mlx import from_pretrained
    from parakeet_mlx.alignment import AlignedToken
    from parakeet_mlx.audio import get_logmel

    ctypes: Any = None
    ctranslate2: Any = None
    WhisperModel: Any = None
else:
    import ctypes

    import ctranslate2
    from faster_whisper import WhisperModel

    AlignedToken = Any
    mx: Any = None
    from_pretrained: Any = None
    get_logmel: Any = None

logger = logging.getLogger(__name__)

AUTO_DEVICE = "auto"
CPU_DEVICE = "cpu"
CUDA_DEVICE = "cuda"
CUDA_COMPUTE_TYPE = "float16"
CPU_COMPUTE_TYPE = "int8"
CUBLAS_SONAME = "libcublas.so.12"
WHISPER_BEAM_SIZE = 1

INT16_FULL_SCALE = 32768.0
WORD_START = " "
OVERLAP_TOLERANCE_S = 0.1
DUPLICATE_WINDOW_S = 1.0
MAX_DUPLICATE_WORDS = 5
BUFFER_TRIM_S = 15.0
SENTENCE_END_MARKS = (".", "?", "!")
NON_WORD_CHARACTERS = re.compile(r"\W")


@dataclass(frozen=True)
class Word:
    text: str
    start_s: float
    end_s: float


@dataclass(frozen=True)
class SpeechUpdate:
    utterance_id: int
    revision: int
    stable: tuple[Word, ...]
    uncertain: tuple[Word, ...]
    final: bool
    heard_s: float

    @property
    def stable_text(self) -> str:
        return " ".join(word.text for word in self.stable)

    @property
    def text(self) -> str:
        return " ".join(word.text for word in (*self.stable, *self.uncertain))


@dataclass(frozen=True)
class TranscriptionFailure:
    utterance_id: int
    final: bool
    text: str


class TranscriptionError(Exception):
    pass


@dataclass(frozen=True)
class Job:
    generation: int
    utterance_id: int
    pcm: bytes
    final: bool


Decoder = Callable[[np.ndarray], list[Word]]


class ParakeetDecoder:
    def __init__(self, model_id: str) -> None:
        self._model = from_pretrained(model_id)

    def __call__(self, samples: np.ndarray) -> list[Word]:
        try:
            mel = get_logmel(mx.array(samples), self._model.preprocessor_config)
            result = self._model.generate(mel)[0]
        except Exception as error:
            raise TranscriptionError(f"Parakeet inference failed: {error}") from error
        return words_of([token for sentence in result.sentences for token in sentence.tokens])


def has_cuda_runtime() -> bool:
    if ctranslate2 is None or ctypes is None:
        return False
    try:
        if ctranslate2.get_cuda_device_count() <= 0:
            return False
        ctypes.CDLL(CUBLAS_SONAME)
    except (OSError, RuntimeError):
        return False
    return True


def load_whisper_model(model_id: str, device: str) -> Any:
    if device == AUTO_DEVICE:
        if has_cuda_runtime():
            try:
                model = WhisperModel(model_id, device=CUDA_DEVICE, compute_type=CUDA_COMPUTE_TYPE)
                logger.info(
                    "faster-whisper loaded %s on %s (%s)",
                    model_id,
                    CUDA_DEVICE,
                    CUDA_COMPUTE_TYPE,
                )
                return model
            except (OSError, RuntimeError) as error:
                logger.info("faster-whisper CUDA init failed (%s), using CPU", error)
        model = WhisperModel(model_id, device=CPU_DEVICE, compute_type=CPU_COMPUTE_TYPE)
        logger.info("faster-whisper loaded %s on %s (%s)", model_id, CPU_DEVICE, CPU_COMPUTE_TYPE)
        return model
    compute = CUDA_COMPUTE_TYPE if device.startswith(CUDA_DEVICE) else CPU_COMPUTE_TYPE
    model = WhisperModel(model_id, device=device, compute_type=compute)
    logger.info("faster-whisper loaded %s on %s (%s)", model_id, device, compute)
    return model


class FasterWhisperDecoder:
    def __init__(
        self,
        model_id: str,
        *,
        device: str = AUTO_DEVICE,
        language: str | None = None,
    ) -> None:
        self._language = language
        self._model = load_whisper_model(model_id, device)

    def __call__(self, samples: np.ndarray) -> list[Word]:
        try:
            segments, _ = self._model.transcribe(
                samples,
                language=self._language,
                word_timestamps=True,
                vad_filter=False,
                beam_size=WHISPER_BEAM_SIZE,
                condition_on_previous_text=False,
            )
            words: list[Word] = []
            for segment in segments:
                for token in segment.words or ():
                    text = token.word.strip()
                    if text:
                        words.append(Word(text, float(token.start), float(token.end)))
            return words
        except Exception as error:
            raise TranscriptionError(f"Whisper inference failed: {error}") from error


def make_decoder(
    model_id: str,
    *,
    device: str = AUTO_DEVICE,
    language: str | None = None,
) -> Decoder:
    if sys.platform == "darwin":
        return ParakeetDecoder(model_id)
    return FasterWhisperDecoder(model_id, device=device, language=language)


def words_of(tokens: list[AlignedToken]) -> list[Word]:
    words: list[Word] = []
    for token in tokens:
        if words and not token.text.startswith(WORD_START):
            last = words[-1]
            words[-1] = Word(last.text + token.text, last.start_s, token.end)
        else:
            words.append(Word(token.text.strip(), token.start, token.end))
    return [word for word in words if word.text.strip()]


class Utterance:
    def __init__(self, utterance_id: int, decode: Callable[[np.ndarray], list[Word]]) -> None:
        self._utterance_id = utterance_id
        self._decode = decode
        self._committed: list[Word] = []
        self._hypothesis: list[Word] = []
        self._trim_s = 0.0
        self._trim_index = 0
        self._revision = 0

    def listen(self, samples: np.ndarray) -> SpeechUpdate:
        fresh = self._decode_new_words(samples)
        agreed = _common_prefix(self._hypothesis, fresh[:-1])
        self._committed.extend(agreed)
        self._hypothesis = fresh[len(agreed) :]
        self._trim_buffer(len(samples) / SAMPLE_RATE)
        return self._announce(samples, final=False)

    def finish(self, samples: np.ndarray) -> SpeechUpdate:
        self._committed.extend(self._decode_new_words(samples))
        self._hypothesis = []
        return self._announce(samples, final=True)

    def _decode_new_words(self, samples: np.ndarray) -> list[Word]:
        tail = samples[round(self._trim_s * SAMPLE_RATE) :]
        if tail.size == 0:
            return []
        shifted = [
            Word(word.text, word.start_s + self._trim_s, word.end_s + self._trim_s)
            for word in self._decode(tail)
        ]
        inside = self._committed[self._trim_index :]
        if inside:
            return _follow_committed(inside, shifted)
        return shifted[self._repeated_word_count(shifted) :]

    def _repeated_word_count(self, fresh: list[Word]) -> int:
        if (
            not self._committed
            or not fresh
            or fresh[0].start_s - self._committed[-1].end_s >= DUPLICATE_WINDOW_S
        ):
            return 0
        longest = min(MAX_DUPLICATE_WORDS, len(self._committed), len(fresh))
        for count in range(longest, 0, -1):
            if _agree(self._committed[-count:], fresh[:count]):
                return count
        return 0

    def _trim_buffer(self, total_s: float) -> None:
        if total_s - self._trim_s <= BUFFER_TRIM_S or not self._committed:
            return
        sentence_ends = [
            index
            for index, word in enumerate(self._committed)
            if word.text.endswith(SENTENCE_END_MARKS)
        ]
        anchor = sentence_ends[-1] if sentence_ends else len(self._committed) - 1
        if self._committed[anchor].end_s > self._trim_s:
            self._trim_s = self._committed[anchor].end_s
            self._trim_index = anchor + 1

    def _announce(self, samples: np.ndarray, *, final: bool) -> SpeechUpdate:
        self._revision += 1
        return SpeechUpdate(
            self._utterance_id,
            self._revision,
            tuple(self._committed),
            tuple(self._hypothesis),
            final,
            len(samples) / SAMPLE_RATE,
        )


class Transcriber(QObject):
    updated = Signal(object)
    failed = Signal(object)

    def __init__(
        self,
        model_id: str,
        *,
        device: str = AUTO_DEVICE,
        language: str | None = None,
    ) -> None:
        super().__init__()
        self._model_id = model_id
        self._device = device
        self._language = language
        self._loaded: Future[Decoder] = Future()
        self._condition = threading.Condition()
        self._finals: deque[tuple[int, bytes]] = deque()
        self._snapshots: dict[int, bytes] = {}
        self._finished: set[int] = set()
        self._generation = 0
        self._closed = False
        self._utterances: dict[int, Utterance] = {}
        self._utterances_generation = 0
        self._worker = threading.Thread(target=self._work, name="transcriber", daemon=True)
        self._worker.start()
        self._loaded.result()

    def listen(self, utterance_id: int, pcm: bytes) -> None:
        _require_whole_samples(pcm)
        with self._condition:
            if utterance_id in self._finished:
                return
            self._snapshots[utterance_id] = pcm
            self._condition.notify()

    def finish(self, utterance_id: int, pcm: bytes) -> None:
        _require_whole_samples(pcm)
        with self._condition:
            self._finished.add(utterance_id)
            self._snapshots.pop(utterance_id, None)
            self._finals.append((utterance_id, pcm))
            self._condition.notify()

    def discard(self) -> None:
        with self._condition:
            self._finals.clear()
            self._snapshots.clear()
            self._finished.clear()
            self._generation += 1

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify()
        self._worker.join()

    def _work(self) -> None:
        try:
            decode = make_decoder(
                self._model_id,
                device=self._device,
                language=self._language,
            )
        except Exception as error:  # noqa: BLE001
            self._loaded.set_exception(error)
            return
        self._loaded.set_result(decode)
        while (job := self._next_job()) is not None:
            self._run(job, decode)

    def _next_job(self) -> Job | None:
        with self._condition:
            self._condition.wait_for(lambda: self._closed or self._finals or self._snapshots)
            if self._closed:
                return None
            if self._utterances_generation != self._generation:
                self._utterances.clear()
                self._utterances_generation = self._generation
            if self._finals:
                utterance_id, pcm = self._finals.popleft()
                return Job(self._generation, utterance_id, pcm, final=True)
            utterance_id = next(iter(self._snapshots))
            return Job(
                self._generation, utterance_id, self._snapshots.pop(utterance_id), final=False
            )

    def _run(self, job: Job, decode: Decoder) -> None:
        try:
            update = self._advance(job, decode)
        except TranscriptionError as error:
            self._utterances.pop(job.utterance_id, None)
            if self._is_current(job):
                self.failed.emit(TranscriptionFailure(job.utterance_id, job.final, str(error)))
            return
        if self._is_current(job):
            self.updated.emit(update)

    def _advance(self, job: Job, decode: Decoder) -> SpeechUpdate:
        utterance = self._utterances.setdefault(
            job.utterance_id, Utterance(job.utterance_id, decode)
        )
        samples = _decode_samples(job.pcm)
        if not job.final:
            return utterance.listen(samples)
        del self._utterances[job.utterance_id]
        return utterance.finish(samples)

    def _is_current(self, job: Job) -> bool:
        with self._condition:
            return not self._closed and job.generation == self._generation


def _agree(left: list[Word], right: list[Word]) -> bool:
    return [_comparable(word) for word in left] == [_comparable(word) for word in right]


def _comparable(word: Word) -> str:
    return NON_WORD_CHARACTERS.sub("", word.text).lower()


def _follow_committed(committed: list[Word], fresh: list[Word]) -> list[Word]:
    matcher = SequenceMatcher(
        None,
        [_comparable(word) for word in committed],
        [_comparable(word) for word in fresh],
        autojunk=False,
    )
    blocks = [block for block in matcher.get_matching_blocks() if block.size]
    if not blocks:
        boundary_s = committed[-1].end_s - OVERLAP_TOLERANCE_S
        return [word for word in fresh if word.start_s >= boundary_s]
    last = blocks[-1]
    unmatched_committed = len(committed) - (last.a + last.size)
    return fresh[last.b + last.size + unmatched_committed :]


def _common_prefix(previous: list[Word], fresh: list[Word]) -> list[Word]:
    length = 0
    for old, new in zip(previous, fresh, strict=False):
        if _comparable(old) != _comparable(new):
            break
        length += 1
    return fresh[:length]


def _require_whole_samples(pcm: bytes) -> None:
    if len(pcm) % 2:
        raise TranscriptionError(f"The utterance holds an odd number of bytes: {len(pcm)}")


def _decode_samples(pcm: bytes) -> np.ndarray:
    int16 = np.frombuffer(pcm, dtype="<i2")
    return int16.astype(np.float32) / INT16_FULL_SCALE
