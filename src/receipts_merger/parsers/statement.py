import hashlib
import re

from receipts_merger.config import ParsingConfig
from receipts_merger.models import ExtractedDocument, Money, SourceSpan, StatementRow
from receipts_merger.parsers.common import (
    DateMatch,
    TextLine,
    find_date,
    find_money,
    infer_currency,
    lines_from_page,
)

LEADING_DAY = re.compile(r"^\s*(?P<day>\d{1,2})(?=\s)")


def parse_statement(
    extracted: ExtractedDocument, config: ParsingConfig
) -> tuple[StatementRow, ...]:
    rows: list[StatementRow] = []
    pages = tuple((page, lines_from_page(page)) for page in extracted.pages)
    statement_year = _statement_year(
        tuple(line for _, lines in pages for line in lines),
        config.day_first,
    )
    for page, lines in pages:
        for line_index, line in enumerate(lines):
            date_match = _transaction_date(
                lines,
                line_index,
                config.day_first,
                statement_year,
            )
            money_matches = find_money(line.text, config.default_statement_currency)
            if date_match is None or date_match.start > 4 or not money_matches:
                continue

            following_date = find_date(line.text[date_match.end :], config.day_first)
            if following_date and following_date.start <= 3:
                description_start = date_match.end + following_date.end
                posted_on = following_date.value
            else:
                description_start = date_match.end
                posted_on = None
            description = line.text[description_start : money_matches[0].start].strip(
                " -|\N{EN DASH}\N{EM DASH}"
            )
            if not description:
                continue

            source = SourceSpan(
                document_id=extracted.document.id,
                page_index=page.index,
                text=line.text,
                box=line.box,
            )
            billed_amount = money_matches[-1].money
            original_amount = money_matches[0].money if len(money_matches) > 1 else None
            continuation_lines = _continuation_lines(
                lines,
                line_index + 1,
                config.day_first,
                statement_year,
                config.default_statement_currency,
            )
            original_amount = original_amount or _original_amount(continuation_lines)
            if original_amount and (
                original_currency := _following_currency(
                    continuation_lines,
                    config.default_statement_currency,
                )
            ):
                original_amount = original_amount.model_copy(update={"currency": original_currency})
            rows.append(
                StatementRow(
                    id=_row_id(extracted.document.id, page.index, line.box.top, line.text),
                    document_id=extracted.document.id,
                    page_index=page.index,
                    transacted_on=date_match.value,
                    posted_on=posted_on,
                    description=description,
                    original_amount=original_amount,
                    billed_amount=billed_amount,
                    source=source,
                    redaction_boxes=tuple(
                        word.box
                        for source_line in (line, *continuation_lines)
                        for word in source_line.words
                    ),
                )
            )
    return tuple(rows)


def _statement_year(lines: tuple[TextLine, ...], day_first: bool) -> int | None:
    for line in lines:
        if match := find_date(line.text, day_first):
            return match.value.year
    return None


def _transaction_date(
    lines: tuple[TextLine, ...],
    line_index: int,
    day_first: bool,
    default_year: int | None,
) -> DateMatch | None:
    line = lines[line_index]
    if match := find_date(line.text, day_first, default_year):
        return match
    if default_year is None or line_index + 1 >= len(lines):
        return None
    day_match = LEADING_DAY.match(line.text)
    if not day_match:
        return None
    combined = f"{day_match.group('day')} {lines[line_index + 1].text}"
    match = find_date(combined, day_first, default_year)
    if match is None or match.start != 0:
        return None
    return DateMatch(match.value, day_match.start(), day_match.end())


def _original_amount(lines: tuple[TextLine, ...]) -> Money | None:
    for line in lines:
        if "original" not in line.text.casefold():
            continue
        if matches := find_money(line.text):
            return matches[0].money
    return None


def _following_currency(
    lines: tuple[TextLine, ...],
    default_currency: str,
) -> str | None:
    for line in lines:
        currency = infer_currency(line.text)
        if currency and currency != default_currency:
            return currency
    return None


def _continuation_lines(
    lines: tuple[TextLine, ...],
    start: int,
    day_first: bool,
    default_year: int | None,
    default_currency: str,
) -> tuple[TextLine, ...]:
    continuation: list[TextLine] = []
    for line_index in range(start, len(lines)):
        date_match = _transaction_date(lines, line_index, day_first, default_year)
        if (
            date_match
            and date_match.start <= 4
            and find_money(lines[line_index].text, default_currency)
        ):
            break
        continuation.append(lines[line_index])
    return tuple(continuation)


def _row_id(document_id: str, page_index: int, top: float, text: str) -> str:
    value = f"{document_id}:{page_index}:{top:.3f}:{text}".encode()
    return hashlib.sha256(value).hexdigest()
