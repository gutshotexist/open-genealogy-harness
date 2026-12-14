from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Isolated local HTR inference worker")
    parser.add_argument("--engine", choices=["trocr", "crnn-ctc"], required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=1)
    return parser


def _trocr(
    model_path: Path,
    images: list[dict[str, Any]],
    *,
    batch_size: int,
) -> list[dict[str, Any]]:
    import torch
    from PIL import Image
    from transformers import (
        AutoImageProcessor,
        AutoTokenizer,
        VisionEncoderDecoderModel,
    )

    # The NAF checkpoint was exported with Transformers 5 and names its
    # generic tokenizer class ``TokenizersBackend``.  Transformers 4 cannot
    # resolve that name through AutoTokenizer, even though tokenizer.json is
    # a regular XLM-R/RoBERTa BPE tokenizer.  Load both standard components
    # explicitly so inference remains local and does not require remote code.
    image_processor = AutoImageProcessor.from_pretrained(
        str(model_path),
        local_files_only=True,
    )
    tokenizer = AutoTokenizer.from_pretrained(
        str(model_path),
        local_files_only=True,
        tokenizer_type="xlm-roberta",
    )
    model = VisionEncoderDecoderModel.from_pretrained(
        str(model_path),
        local_files_only=True,
        use_safetensors=True,
    ).eval()

    results: list[dict[str, Any]] = []
    for start in range(0, len(images), batch_size):
        entries = images[start : start + batch_size]
        opened = [
            Image.open(entry["path"]).convert("RGB")
            for entry in entries
        ]
        try:
            pixel_values = image_processor(
                images=opened,
                return_tensors="pt",
            ).pixel_values
            with torch.inference_mode():
                generated = model.generate(
                    pixel_values,
                    max_new_tokens=256,
                    num_beams=1,
                )
            texts = tokenizer.batch_decode(
                generated,
                skip_special_tokens=True,
            )
        finally:
            for image in opened:
                image.close()
        for entry, text in zip(entries, texts):
            results.append(
                {
                    "id": entry["id"],
                    "path": entry["path"],
                    "text": text.strip(),
                    "confidence": None,
                }
            )
    return results


def _crnn_ctc(
    model_path: Path,
    images: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    import torch
    from PIL import Image
    from torch import nn
    from torchvision.transforms.functional import pil_to_tensor

    class CRNN(nn.Module):
        def __init__(self, classes: int):
            super().__init__()
            layers: list[nn.Module] = []
            input_channels = 1
            for output_channels, pool in zip(
                [12, 24, 48, 48],
                [2, 2, 0, 2],
            ):
                layers.extend(
                    [
                        nn.Conv2d(
                            input_channels,
                            output_channels,
                            kernel_size=3,
                            padding=1,
                        ),
                        nn.BatchNorm2d(output_channels),
                        nn.LeakyReLU(0.2, inplace=True),
                    ]
                )
                if pool:
                    layers.append(nn.MaxPool2d(kernel_size=2, stride=2))
                input_channels = output_channels
            self.cnn = nn.Sequential(*layers)
            self.rnn = nn.LSTM(
                input_size=48 * 16,
                hidden_size=256,
                num_layers=3,
                dropout=0.5,
                bidirectional=True,
            )
            self.output_dropout = nn.Dropout(0.5)
            self.fc = nn.Linear(512, classes)

        def forward(self, value):
            value = self.cnn(value)
            batch, channels, height, width = value.shape
            value = value.permute(3, 0, 1, 2).reshape(
                width,
                batch,
                channels * height,
            )
            value, _ = self.rnn(value)
            return self.fc(self.output_dropout(value)).log_softmax(dim=2)

    checkpoint = torch.load(
        model_path,
        map_location="cpu",
        weights_only=True,
    )
    state = checkpoint["model_state_dict"]
    model = CRNN(state["fc.weight"].shape[0])
    model.load_state_dict(state, strict=True)
    model.eval()
    index_to_character = checkpoint["idx2char"]

    results: list[dict[str, Any]] = []
    for entry in images:
        with Image.open(entry["path"]) as source:
            image = source.convert("L")
        width = max(1, round(128 * image.width / image.height))
        image = image.resize((width, 128), Image.Resampling.LANCZOS)
        tensor = (
            pil_to_tensor(image)
            .float()
            .div(255.0)
            .sub(0.5)
            .div(0.5)
            .unsqueeze(0)
        )
        with torch.inference_mode():
            probabilities = model(tensor).exp()
        confidence_values, indices = probabilities.max(dim=2)
        characters: list[str] = []
        character_confidences: list[float] = []
        previous = -1
        for index, confidence in zip(
            indices[:, 0].tolist(),
            confidence_values[:, 0].tolist(),
        ):
            if index and index != previous:
                character = index_to_character.get(index, "")
                if character:
                    characters.append(character)
                    character_confidences.append(confidence)
            previous = index
        results.append(
            {
                "id": entry["id"],
                "path": entry["path"],
                "text": "".join(characters),
                "confidence": (
                    sum(character_confidences) / len(character_confidences)
                    if character_confidences
                    else 0.0
                ),
            }
        )
    return results


def main() -> int:
    args = _parser().parse_args()
    import torch

    torch.set_num_threads(max(1, args.threads))
    request = json.loads(args.request.read_text(encoding="utf-8"))
    images = request.get("images") or []
    started = time.monotonic()
    if args.engine == "trocr":
        results = _trocr(
            args.model.resolve(),
            images,
            batch_size=max(1, args.batch_size),
        )
    else:
        results = _crnn_ctc(args.model.resolve(), images)
    payload = {
        "version": 1,
        "engine": args.engine,
        "model": str(args.model.resolve()),
        "device": "cpu",
        "threads": max(1, args.threads),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "results": results,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
