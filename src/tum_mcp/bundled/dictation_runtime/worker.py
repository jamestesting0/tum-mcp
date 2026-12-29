"""Isolated CPU recognizer. Only the local preview owns this pipe."""

import json
import sys
from importlib.metadata import version
from pathlib import Path


def main(root: Path) -> None:
    # The parent launches us with -I -S. Never use the active course or base site packages.
    sys.path.insert(0, str(root / "packages"))
    for requirement in Path(__file__).with_name("requirements.in").read_text().splitlines():
        package, expected = requirement.split("==")
        if version(package) != expected:
            raise RuntimeError("Unexpected dictation runtime")
    import numpy as np
    import sherpa_onnx

    recognizer = sherpa_onnx.OfflineRecognizer.from_cohere_transcribe(
        encoder=str(root / "encoder.onnx"),
        decoder=str(root / "decoder.onnx"),
        tokens=str(root / "tokens.txt"),
        language="en",
        use_itn=True,
        num_threads=3,
    )
    print("ready", flush=True)
    source = sys.stdin.buffer
    while header := source.read(4):
        size = int.from_bytes(header, "little")
        if len(header) != 4 or size <= 0 or size > 800_000 or size % 2:
            return
        audio = source.read(size)
        if len(audio) != size:
            return
        samples = np.frombuffer(audio, dtype="<i2").astype(np.float32) / 32768
        stream = recognizer.create_stream()
        stream.accept_waveform(16000, samples)
        recognizer.decode_stream(stream)
        print(json.dumps(stream.result.text.strip()), flush=True)
        del stream, samples, audio


if __name__ == "__main__":
    main(Path(sys.argv[1]))
