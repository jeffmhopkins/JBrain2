"""One cutout, in a process of its own (tts_server.py `matte`): BiRefNet-lite's ONNX path and
the picture's side as arguments, side² raw RGB bytes on stdin, side² coverage bytes on stdout.
A run peaks near 7 GB, and exiting is the one sure way to give all of it back."""

from __future__ import annotations

import sys

import numpy as np
import onnxruntime as ort

# ImageNet's mean and spread, which the model was trained on.
MEAN = np.asarray((0.485, 0.456, 0.406), "float32")
STD = np.asarray((0.229, 0.224, 0.225), "float32")
THREADS = 4


def main() -> None:
    model, side = sys.argv[1], int(sys.argv[2])
    rgb = sys.stdin.buffer.read()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = THREADS
    # The process ends after one run, so an arena would only add to the peak.
    opts.enable_cpu_mem_arena = False
    session = ort.InferenceSession(model, opts, providers=["CPUExecutionProvider"])
    x = np.frombuffer(rgb, np.uint8).reshape(side, side, 3).astype("float32") / 255
    x = ((x - MEAN) / STD).transpose(2, 0, 1)[None]
    out = session.run(None, {session.get_inputs()[0].name: x})[0].reshape(side, side)
    # The export ends on logits, not coverage.
    cover = 1 / (1 + np.exp(-out))
    sys.stdout.buffer.write((cover * 255 + 0.5).clip(0, 255).astype(np.uint8).tobytes())


if __name__ == "__main__":
    main()
