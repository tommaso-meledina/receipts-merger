from datetime import date
from decimal import Decimal
from pathlib import Path

from receipts_merger.config import ParsingConfig
from receipts_merger.models import DocumentKind
from receipts_merger.parsers import parse_receipt, parse_statement
from receipts_merger.parsers.common import find_money, parse_date
from tests.helpers import extracted_document


def test_parse_localized_money() -> None:
    european = find_money("Total EUR 1.234,56")
    american = find_money("Total USD 1,234.56")
    shortened = find_money("Total $17.5")
    numeric_date = find_money("Date 09.08.2026", "USD")

    assert european[0].money.amount == Decimal("1234.56")
    assert american[0].money.amount == Decimal("1234.56")
    assert shortened[0].money.amount == Decimal("17.5")
    assert numeric_date == ()


def test_parse_mixed_case_multi_word_currency_label() -> None:
    prefixed = find_money("Dollari Statunitensi 12,34")
    suffixed = find_money("12,34 Dollari Statunitensi")

    assert prefixed[0].money.currency == "USD"
    assert prefixed[0].money.amount == Decimal("12.34")
    assert suffixed[0].money.currency == "USD"
    assert suffixed[0].money.amount == Decimal("12.34")


def test_parse_date_order() -> None:
    assert parse_date("06/07/2026", day_first=True) == date(2026, 7, 6)
    assert parse_date("06/07/2026", day_first=False) == date(2026, 6, 7)
    assert parse_date("06/16/2026", day_first=True) == date(2026, 6, 16)
    assert parse_date("16/06/2026", day_first=False) == date(2026, 6, 16)
    assert parse_date("06.07.26", day_first=True) == date(2026, 7, 6)
    assert parse_date("June 7, 2026") == date(2026, 6, 7)
    assert parse_date("7 June 2026") == date(2026, 6, 7)


def test_parse_receipt_fields() -> None:
    extracted = extracted_document(
        ("Example Taxi", "Date 16/06/2026", "Total USD 12.34"),
        DocumentKind.RECEIPT,
    )

    receipt = parse_receipt(extracted, ParsingConfig())

    assert receipt.merchant == "Example Taxi"
    assert receipt.purchased_on == date(2026, 6, 16)
    assert receipt.total is not None
    assert receipt.total.amount == Decimal("12.34")
    assert receipt.total.currency == "USD"
    assert len(receipt.sources) == 3


def test_parse_receipt_uses_filename_date_and_default_currency() -> None:
    extracted = extracted_document(
        ("Example Cafe", "Date 09/08/2026", "Total 17.5"),
        DocumentKind.RECEIPT,
    )
    extracted = extracted.model_copy(
        update={
            "document": extracted.document.model_copy(
                update={"path": Path("20260908-example-cafe.pdf")}
            )
        }
    )

    receipt = parse_receipt(extracted, ParsingConfig(), default_currency="USD")

    assert receipt.purchased_on == date(2026, 9, 8)
    assert receipt.total is not None
    assert receipt.total.amount == Decimal("17.5")
    assert receipt.total.currency == "USD"


def test_parse_receipt_uses_explicit_merchant_field() -> None:
    extracted = extracted_document(
        ("WELCOME", "Location: Example Cafe", "Date 16/06/2026", "Total USD 12.34"),
        DocumentKind.RECEIPT,
    )

    receipt = parse_receipt(extracted, ParsingConfig())

    assert receipt.merchant == "Example Cafe"


def test_parse_receipt_calculates_unreadable_total() -> None:
    extracted = extracted_document(
        (
            "Example Cafe",
            "Date 03/12/2026",
            "Subtotal $18.50",
            "1.30",
            "Tax",
            "Total unreadable",
            "Tip 1.85",
        ),
        DocumentKind.RECEIPT,
    )

    receipt = parse_receipt(extracted, ParsingConfig())

    assert receipt.total is not None
    assert receipt.total.amount == Decimal("21.65")
    assert receipt.total.currency == "USD"


def test_parse_receipt_extracts_filename_merchant_hint() -> None:
    extracted = extracted_document(
        ("PERCORSO", "DA PIACENZA"),
        DocumentKind.RECEIPT,
    )
    extracted = extracted.model_copy(
        update={
            "document": extracted.document.model_copy(update={"path": Path("20260616-taxi.pdf")})
        }
    )

    receipt = parse_receipt(extracted, ParsingConfig())

    assert receipt.merchant == "DA PIACENZA"
    assert receipt.merchant_hint == "taxi"


def test_parse_statement_row() -> None:
    extracted = extracted_document(
        ("Transactions", "16/06/2026 EXAMPLE TAXI USD 12.34 EUR 11.42"),
        DocumentKind.STATEMENT,
    )

    rows = parse_statement(extracted, ParsingConfig())

    assert len(rows) == 1
    assert rows[0].description == "EXAMPLE TAXI"
    assert rows[0].transacted_on == date(2026, 6, 16)
    assert rows[0].original_amount is not None
    assert rows[0].original_amount.currency == "USD"
    assert rows[0].billed_amount.amount == Decimal("11.42")
    assert rows[0].billed_amount.currency == "EUR"
    assert len(rows[0].redaction_boxes) == 7


def test_parse_statement_transaction_and_posting_dates() -> None:
    extracted = extracted_document(
        ("16.06.26 17.06.26 EXAMPLE TAXI 11,42",),
        DocumentKind.STATEMENT,
    )

    rows = parse_statement(extracted, ParsingConfig())

    assert rows[0].transacted_on == date(2026, 6, 16)
    assert rows[0].posted_on == date(2026, 6, 17)
    assert rows[0].description == "EXAMPLE TAXI"


def test_parse_original_currency_from_following_line() -> None:
    extracted = extracted_document(
        (
            "16.06.26 17.06.26 EXAMPLE TAXI 12.34 11,42",
            "Dollari USA",
            "Exchange rate details",
        ),
        DocumentKind.STATEMENT,
    )

    rows = parse_statement(extracted, ParsingConfig())

    assert rows[0].original_amount is not None
    assert rows[0].original_amount.currency == "USD"
    assert rows[0].original_amount.amount == Decimal("12.34")
    assert rows[0].billed_amount.currency == "EUR"
    assert len(rows[0].redaction_boxes) == 11


def test_parse_account_activity_row_with_localized_short_date() -> None:
    extracted = extracted_document(
        (
            "10/12/26 American Express Account Activity",
            "3 dic FLOUR BAKERY CAFE CAMBRIDGE 20,54 €",
            "Will appear on your 20 dic 2026 statement as FLOUR BAKERY CAFE",
            "FOREIGN TRANSACTION DETAILS",
            "Original Amount 21.65 Dollari Statunitensi",
            "Exchange Rate 1.0803",
        ),
        DocumentKind.STATEMENT,
    )

    rows = parse_statement(extracted, ParsingConfig())

    assert len(rows) == 1
    assert rows[0].transacted_on == date(2026, 12, 3)
    assert rows[0].description == "FLOUR BAKERY CAFE CAMBRIDGE"
    assert rows[0].original_amount is not None
    assert rows[0].original_amount.amount == Decimal("21.65")
    assert rows[0].original_amount.currency == "USD"
    assert rows[0].billed_amount.amount == Decimal("20.54")


def test_parse_account_activity_row_with_split_day_and_month() -> None:
    extracted = extracted_document(
        (
            "10/12/26 American Express Account Activity",
            "30 TAXI 25 PIACENZA 120,00 €",
            "nov VIA CRISTOFORO POGGIALI",
        ),
        DocumentKind.STATEMENT,
    )

    rows = parse_statement(extracted, ParsingConfig())

    assert len(rows) == 1
    assert rows[0].transacted_on == date(2026, 11, 30)
    assert rows[0].description == "TAXI 25 PIACENZA"
    assert rows[0].billed_amount.amount == Decimal("120.00")
