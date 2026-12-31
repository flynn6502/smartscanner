"""CLI entrypoint for the PHP bridge: PDF path in → ZIP path out."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "2")
os.environ.setdefault("OPENCV_NUM_THREADS", "2")
os.environ.setdefault("ORT_NUM_THREADS", "2")


def _fail(message: str, code: int = 1) -> int:
    print(json.dumps({"error": message}, ensure_ascii=False), file=sys.stderr)
    return code


def main() -> int:
    if len(sys.argv) != 3:
        return _fail("Uso: split_cli.py <entrada.pdf> <saida.zip>", 2)

    try:
        from receipt_splitter import process_pdf
    except ModuleNotFoundError as exc:
        missing = getattr(exc, "name", None) or str(exc)
        return _fail(
            "Dependência Python ausente ("
            + missing
            + "). No servidor: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
        )

    pdf_path = Path(sys.argv[1])
    zip_path = Path(sys.argv[2])

    try:
        _zip_bytes, count = process_pdf(pdf_path.read_bytes(), zip_path=zip_path)
    except Exception as exc:  # noqa: BLE001
        return _fail(str(exc))

    print(json.dumps({"count": count}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
