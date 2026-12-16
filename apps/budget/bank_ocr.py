"""Local OCR and conservative transaction extraction for bank screenshots."""

from __future__ import annotations

import os
import re
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

TESSERACT_CMD = os.environ.get("TESSERACT_CMD", "tesseract")
MAX_IMAGE_BYTES = 12 * 1024 * 1024
ALLOWED_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}

RU_MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}

# Dashes Tesseract uses for the bank's minus, including ones glued to the shop name.
_DASH = "−–—\\-‐‑‒―－"
# A day digit is often read as a lookalike letter: 3→З, 0→О, 6→б.
_DAY_FIX = str.maketrans({"З": "3", "з": "3", "О": "0", "о": "0", "Б": "6", "б": "6"})
AMOUNT_RE = re.compile(
    rf"(?<![\d])([{_DASH}])?\s*"
    rf"(\d+(?:[ \u00a0]\d{{3}})*(?:[,.]\d{{1,3}})?)"
    rf"(?!\d)"
)
DATE_RE = re.compile(r"^\s*([0-9ЗзОоБб]{1,2})\s*([а-яё]+)", re.IGNORECASE)

CATEGORY_RULES = (
    ("food", ("пятёр", "пятер", "магнит", "перекр", "вкусвилл", "супермар", "продукт")),
    ("cafes", ("вкусно", "ресторан", "кафе", "кофе", "бургер", "пицц", "фастфуд")),
    ("transport", ("такси", "яндекс go", "метро", "транспорт", "азс", "бензин", "доставк")),
    ("housing", ("аренд", "ипотек")),
    ("utilities", ("жкх", "коммун", "электр", "водоканал")),
    ("health", ("аптек", "мед", "клиник", "стомат")),
    ("kids", ("детск", "ребен", "ребён", "школ", "садик")),
    ("clothes", ("одеж", "обув", "lamoda", "zolla")),
    ("entertainment", ("кино", "театр", "игр", "развлеч")),
    ("subscriptions", ("подписк", "яндекс плюс", "icloud", "netflix", "spotify")),
    ("gifts", ("подар",)),
)


def ensure_ocr_available() -> None:
    try:
        result = subprocess.run(
            [TESSERACT_CMD, "--list-langs"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    except (FileNotFoundError, subprocess.SubprocessError) as exc:
        raise ValueError(
            "Local OCR is not installed. Install tesseract-ocr and tesseract-ocr-rus on the Pi."
        ) from exc
    languages = result.stdout + result.stderr
    if "rus" not in languages:
        raise ValueError("Russian OCR data is missing. Install tesseract-ocr-rus on the Pi.")


def recognize(image_path: Path) -> str:
    ensure_ocr_available()
    try:
        result = subprocess.run(
            [
                TESSERACT_CMD,
                str(image_path),
                "stdout",
                "-l",
                "rus+eng",
                "--psm",
                "6",
                "-c",
                "preserve_interword_spaces=1",
            ],
            capture_output=True,
            text=True,
            timeout=45,
            check=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("OCR took too long. Try a smaller or clearer screenshot.") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError("Could not read this screenshot.") from exc
    return result.stdout


def _transaction_date(line: str, reference: date) -> date | None:
    normalized = line.strip().lower()
    if normalized.startswith("сегодня"):
        return reference
    if normalized.startswith("вчера"):
        return reference - timedelta(days=1)
    match = DATE_RE.match(normalized)
    if not match:
        return None
    month = RU_MONTHS.get(match.group(2))
    if month is None:
        return None
    try:
        day = int(match.group(1).translate(_DAY_FIX))
        candidate = date(reference.year, month, day)
    except ValueError:
        return None
    if candidate > reference + timedelta(days=7):
        candidate = date(reference.year - 1, month, day)
    return candidate


def _category(text: str) -> str:
    lowered = text.lower()
    if any(word in lowered for word in ("перевод", "елена", "алекс", "сергей")):
        return "other"
    for category, words in CATEGORY_RULES:
        if any(word in lowered for word in words):
            return category
    return "other"


def _merchant(line: str, match: re.Match[str], previous: str) -> str:
    before = line[: match.start()].strip(" ·|")
    before = re.sub(r"^[^\wА-Яа-яЁё]+", "", before)
    before = re.sub(r"\s+", " ", before).strip()
    if before:
        return before
    return re.sub(r"\s+", " ", previous).strip(" ·|").strip()


def _expense_amount(line: str) -> re.Match[str] | None:
    """First spend on the line.

    A minus sign marks a spend. A kopeck amount without one is still a spend:
    Tesseract sometimes drops the minus, while the month totals at the top are
    whole rubles. One extra digit after the kopecks is a misread ruble sign.
    """
    for match in AMOUNT_RE.finditer(line):
        sign, raw = match.group(1) or "", match.group(2)
        if not sign and "," not in raw and "." not in raw:
            continue
        return match
    return None


def _normalize_amount(raw: str) -> str:
    amount = raw.replace(" ", "").replace("\u00a0", "").replace(",", ".")
    if "." not in amount:
        return amount + ".00"
    whole, frac = amount.split(".", 1)
    if len(frac) == 3:
        frac = frac[:2]
    elif len(frac) == 1:
        frac = frac + "0"
    return f"{whole}.{frac}"


def parse_transactions(text: str, reference_date: str) -> list[dict[str, str]]:
    try:
        reference = datetime.strptime(reference_date, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("Reference date must use YYYY-MM-DD") from exc

    current_date = reference
    previous_line = ""
    transactions: list[dict[str, str]] = []
    for raw_line in text.splitlines():
        line = " ".join(raw_line.replace("\u00a0", " ").split())
        if not line:
            continue
        heading_date = _transaction_date(line, reference)
        if heading_date is not None:
            current_date = heading_date
            previous_line = ""
            # A day heading can share a line with its total ("4 ноября -11 651").
            # That total has no shop name, so it is not saved. A purchase glued
            # onto the same line still is.
            remainder = DATE_RE.sub("", line, count=1).strip()
            if not remainder or remainder == line:
                continue
            line = remainder
        match = _expense_amount(line)
        if not match:
            previous_line = line
            continue
        merchant = _merchant(line, match, previous_line)
        if not merchant or merchant.lower() in {"траты", "доходы", "операции"}:
            previous_line = line
            continue
        amount = _normalize_amount(match.group(2))
        transactions.append(
            {
                "occurred_on": current_date.isoformat(),
                "amount": amount,
                "note": merchant[:200],
                "category": _category(merchant),
            }
        )
        previous_line = line
    if not transactions:
        raise ValueError(
            "No expenses were recognized. Crop the screenshot to the transaction list or enter them manually."
        )
    return transactions
