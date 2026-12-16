"""Turn repeated form fields into the rows that should be saved."""

from __future__ import annotations


def _aligned(columns: list[list[str]], label: str) -> None:
    if len({len(column) for column in columns}) != 1:
        raise ValueError(f"Each {label} row is incomplete")


def income_rows(
    occurred_on: list[str],
    source: list[str],
    gross: list[str],
    ten: list[str],
    everyday: list[str],
    savings: list[str],
    note: list[str],
) -> list[tuple[int, str, str, str, str, str, str, str]]:
    _aligned([occurred_on, source, gross, ten, everyday, savings, note], "income")
    rows: list[tuple[int, str, str, str, str, str, str, str]] = []
    for index, parts in enumerate(
        zip(occurred_on, source, gross, ten, everyday, savings, note), start=1
    ):
        day, src, gross_raw, ten_raw, everyday_raw, savings_raw, row_note = parts
        if not any(part.strip() for part in (gross_raw, ten_raw, everyday_raw, savings_raw, row_note)):
            continue
        rows.append(
            (index, day, src, gross_raw, ten_raw, everyday_raw, savings_raw, row_note.strip())
        )
    if not rows:
        raise ValueError("Add at least one income")
    return rows


def expense_rows(
    occurred_on: list[str],
    pot: list[str],
    amount: list[str],
    category: list[str],
    note: list[str],
) -> list[tuple[int, str, str, str, str, str]]:
    _aligned([occurred_on, pot, amount, category, note], "expense")
    rows: list[tuple[int, str, str, str, str, str]] = []
    for index, parts in enumerate(zip(occurred_on, pot, amount, category, note), start=1):
        day, row_pot, amount_raw, row_category, row_note = parts
        if not amount_raw.strip() and not row_note.strip():
            continue
        rows.append((index, day, row_pot, amount_raw, row_category.strip(), row_note.strip()))
    if not rows:
        raise ValueError("Add at least one expense")
    return rows
