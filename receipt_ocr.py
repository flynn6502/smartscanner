"""OCR helpers to read emission date and purchase total from receipt crops."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

# Shared hosting caps CPU around 2 cores. Unlimited ONNX/OpenCV threads
# inflate memory and can get the process killed (exit 137).
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("NUMEXPR_NUM_THREADS", "2")
os.environ.setdefault("OPENCV_NUM_THREADS", "2")
os.environ.setdefault("ORT_NUM_THREADS", "2")

import cv2
import numpy as np

cv2.setNumThreads(2)

_DATE_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*[\/\-.]\s*(\d{1,2})\s*[\/\-.]\s*(\d{4}|\d{2})"
)
_DATE_SPACE_YEAR_RE = re.compile(
    r"(?<!\d)(\d{1,2})\s*[\/\-.]\s*(\d{1,2})\s+(\d{4}|\d{2})(?!\d)"
)
_MONEY_RE = re.compile(
    r"(?<!\d)(\d{1,3}(?:\.\d{3})*,\d{1,2}|\d+,\d{1,2}|\d+\.\d{2})(?!\d)"
)
_TIME_AFTER_DATE_RE = re.compile(
    r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\s*$"
)
_LEI_AMOUNT_RE = re.compile(r"12741\s*/\s*2012\D{0,8}$")

_AMOUNT_HINTS = (
    "valor a pagar",
    "valor apagar",
    "valor pago",
    "valor pag",
    "vl pago",
    "total a pagar",
    "total receber",
    "total recebido",
    "cartao de debito",
    "cartao de credito",
    "dinheiro",
    "valor total",
    "vl total",
    "total r$",
    "total:",
)

_DATE_HINTS = (
    "emissao",
    "emissão",
    "data de autorizacao",
    "data de autorização",
    "data:",
    "data ",
    "emissao:",
    "emissao ",
)


@dataclass
class ReceiptFields:
    issued_on: date | None
    amount: float | None
    text: str
    blank: bool


@lru_cache(maxsize=1)
def _engine():
    logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    from rapidocr import RapidOCR

    # Default det resize upscales the short side to 736px. Thin scan strips
    # then become thousands of pixels wide and spike memory above 1 GB.
    engine = RapidOCR(
        params={
            "Global.log_level": "error",
            "Global.max_side_len": 1600,
            "EngineConfig.onnxruntime.intra_op_num_threads": 2,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Det.limit_type": "max",
            "Det.limit_side_len": 1600,
        }
    )
    logging.getLogger("RapidOCR").setLevel(logging.ERROR)
    return engine


def _normalize(text: str) -> str:
    table = str.maketrans(
        {
            "Á": "A",
            "À": "A",
            "Ã": "A",
            "Â": "A",
            "É": "E",
            "Ê": "E",
            "Í": "I",
            "Ó": "O",
            "Ô": "O",
            "Õ": "O",
            "Ú": "U",
            "Ç": "C",
            "á": "a",
            "à": "a",
            "ã": "a",
            "â": "a",
            "é": "e",
            "ê": "e",
            "í": "i",
            "ó": "o",
            "ô": "o",
            "õ": "o",
            "ú": "u",
            "ç": "c",
        }
    )
    return text.translate(table)


def _parse_year(raw: str) -> int | None:
    year = int(raw)
    if year < 100:
        year += 2000
    if 2000 <= year <= 2100:
        return year
    return None


def _make_date(day: int, month: int, year: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_amount(raw: str) -> float | None:
    token = raw.strip()
    if "," in token:
        token = token.replace(".", "").replace(",", ".")
        if token.count(".") == 1 and len(token.split(".")[-1]) == 1:
            token += "0"
    try:
        value = float(token)
    except ValueError:
        return None
    if value <= 0 or value > 1_000_000:
        return None
    return round(value, 2)


def _money_matches(text: str) -> list[float]:
    found: list[float] = []
    for match in _MONEY_RE.finditer(text):
        prefix = text[max(0, match.start() - 24) : match.start()]
        suffix = text[match.end() : match.end() + 6]
        if _TIME_AFTER_DATE_RE.search(prefix) or _LEI_AMOUNT_RE.search(prefix):
            continue
        if re.match(r"[/-]\d{2,4}", suffix) or re.search(r"\d[/-]$", prefix):
            continue
        value = _parse_amount(match.group(1))
        if value is not None:
            found.append(value)
    return found


def format_amount(value: float) -> str:
    whole, frac = f"{value:.2f}".split(".")
    groups: list[str] = []
    while whole:
        groups.append(whole[-3:])
        whole = whole[:-3]
    return ".".join(reversed(groups)) + "," + frac


def format_receipt_filename(issued_on: date | None, amount: float | None) -> str:
    date_part = issued_on.isoformat() if issued_on else "sem-data"
    amount_part = format_amount(amount) if amount is not None else "sem-valor"
    return f"{date_part}  compra {amount_part}.pdf"


def _date_from_digit_string(item: str) -> date | None:
    if len(item) == 6:
        year = _parse_year(item[4:])
        return _make_date(int(item[:2]), int(item[2:4]), year or 0)
    if len(item) == 8:
        year = _parse_year(item[4:])
        return _make_date(int(item[:2]), int(item[2:4]), year or 0)
    return None


def _best_date_from_digits(digits: str) -> date | None:
    direct = _date_from_digit_string(digits)
    if direct:
        return direct
    if len(digits) != 7:
        return None

    ranked: list[tuple[int, date]] = []
    for i in range(7):
        parsed = _date_from_digit_string(digits[:i] + digits[i + 1 :])
        if not parsed:
            continue
        score = 0
        if 0 < i < 6:
            score += 2
        if digits[i] == "1":
            score += 2
        if parsed.day >= 10:
            score += 1
        if parsed.month >= 10:
            score += 1
        ranked.append((score, parsed))
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0], reverse=True)
    return ranked[0][1]


def _extract_dates(text: str) -> list[tuple[date, int]]:
    found: list[tuple[date, int]] = []
    for regex in (_DATE_RE, _DATE_SPACE_YEAR_RE):
        for match in regex.finditer(text):
            year = _parse_year(match.group(3))
            if year is None:
                continue
            parsed = _make_date(int(match.group(1)), int(match.group(2)), year)
            if parsed:
                found.append((parsed, match.start()))
        if found:
            return found

    for match in re.finditer(r"(?<!\d)(\d{6,8})(?!\d)", text):
        parsed = _best_date_from_digits(match.group(1))
        if parsed:
            found.append((parsed, match.start()))
    return found


def _pick_date(text: str) -> date | None:
    dates = _extract_dates(text)
    if not dates:
        return None
    lowered = _normalize(text).lower()
    for hint in _DATE_HINTS:
        pos = lowered.find(hint)
        if pos < 0:
            continue
        nearby = [item for item in dates if abs(item[1] - pos) < 48]
        if nearby:
            nearby.sort(key=lambda item: abs(item[1] - pos))
            return nearby[0][0]
    return dates[0][0]


def _pick_amount(text: str) -> float | None:
    lowered = _normalize(text).lower()
    candidates: list[tuple[int, float]] = []

    for rank, hint in enumerate(_AMOUNT_HINTS):
        start = 0
        while True:
            pos = lowered.find(hint, start)
            if pos < 0:
                break
            window = text[pos : pos + 90]
            monies = _money_matches(window)
            if monies:
                chosen = monies[-1]
                candidates.append((rank, chosen))
            start = pos + len(hint)

    if candidates:
        candidates.sort(key=lambda item: item[0])
        return candidates[0][1]

    # Handwritten slips often have a single line total such as 68,00.
    monies = _money_matches(text)
    if not monies:
        return None
    return max(monies)


def _prepare_for_ocr(image_bgr: np.ndarray) -> np.ndarray:
    h, w = image_bgr.shape[:2]
    longest = max(h, w)
    shortest = max(1, min(h, w))
    max_side = 1600
    # Keep the old short-side upscale when the result still fits in memory.
    scale = 1.0
    if shortest < 736 and longest * (736 / shortest) <= max_side:
        scale = 736 / shortest
    elif longest > max_side or shortest < 736:
        scale = max_side / longest
    if abs(scale - 1.0) < 0.01:
        return image_bgr
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
    return cv2.resize(image_bgr, (new_w, new_h), interpolation=interp)


def _ocr_image(image_bgr: np.ndarray) -> str:
    result = _engine()(_prepare_for_ocr(image_bgr))
    txts = getattr(result, "txts", None) or ()
    return "\n".join(str(t) for t in txts if t)


def _rotate(image_bgr: np.ndarray, k: int) -> np.ndarray:
    if k == 0:
        return image_bgr
    return np.ascontiguousarray(np.rot90(image_bgr, k))


def _ink_ratio(image_bgr: np.ndarray) -> float:
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    return float((gray < 195).mean())


def _alnum_count(text: str) -> int:
    return sum(ch.isalnum() for ch in text)


def read_receipt_fields(image_bgr: np.ndarray) -> ReceiptFields:
    """OCR a receipt crop and extract date, amount and blank status."""
    ink = _ink_ratio(image_bgr)
    best_text = _ocr_image(image_bgr)
    issued_on = _pick_date(best_text)
    amount = _pick_amount(best_text)

    # Blank / verso: no readable text. Skip extra rotations.
    if _alnum_count(best_text) < 8 and issued_on is None and amount is None:
        return ReceiptFields(issued_on=None, amount=None, text=best_text, blank=True)

    if issued_on is None or amount is None:
        for k in (1, 3, 2):
            text = _ocr_image(_rotate(image_bgr, k))
            date_k = _pick_date(text)
            amount_k = _pick_amount(text)
            score = _alnum_count(text) + (40 if date_k else 0) + (40 if amount_k is not None else 0)
            best_score = _alnum_count(best_text) + (40 if issued_on else 0) + (40 if amount is not None else 0)
            if score > best_score:
                best_text, issued_on, amount = text, date_k, amount_k
            if issued_on and amount is not None:
                break

    alnum = _alnum_count(best_text)
    blank = issued_on is None and amount is None and alnum < 20
    return ReceiptFields(issued_on=issued_on, amount=amount, text=best_text, blank=blank)
