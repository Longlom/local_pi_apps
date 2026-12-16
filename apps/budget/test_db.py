import tempfile
import unittest
import sqlite3
from pathlib import Path

import batch
import bank_ocr
import charts
import db
from money import format_money, parse_money, ten_percent


class BudgetDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "t.sqlite"
        self.conn = db.connect(self.path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_income_split_and_month(self):
        gross = parse_money("10000")
        ten = ten_percent(gross)
        everyday = parse_money("6000")
        savings = gross - ten - everyday
        db.add_income(self.conn, "2026-09-05", gross, "job_5", "", ten, everyday, savings)
        bals = db.balances(self.conn)
        self.assertEqual(bals["ten"], ten)
        self.assertEqual(bals["everyday"], everyday)
        self.assertEqual(bals["savings"], savings)
        summary = db.month_summary(self.conn, 2026, 9)
        self.assertEqual(summary["ten"], ten)
        self.assertEqual(summary["saved_local"], ten + savings)
        db.add_expense(
            self.conn, "2026-09-06", "everyday", parse_money("500"), "food", "", False
        )
        self.assertEqual(db.balances(self.conn)["everyday"], everyday - parse_money("500"))
        summary = db.month_summary(self.conn, 2026, 9)
        self.assertEqual(summary["spent_local"], parse_money("500"))

    def test_ten_needs_confirm(self):
        db.add_income(
            self.conn, "2026-09-20", 10000, "job_20", "", 1000, 5000, 4000
        )
        with self.assertRaises(ValueError):
            db.add_expense(self.conn, "2026-09-21", "ten", 100, "other", "", False)

    def test_fx_is_not_spend(self):
        db.add_income(
            self.conn, "2026-09-20", 10000, "job_20", "", 1000, 5000, 4000
        )
        db.add_fx(self.conn, "2026-09-21", "everyday", 2000, 50, "")
        bals = db.balances(self.conn)
        self.assertEqual(bals["everyday"], 3000)
        self.assertEqual(bals["usd"], 50)
        summary = db.month_summary(self.conn, 2026, 9)
        self.assertEqual(summary["spent_local"], 0)
        self.assertEqual(summary["usd_bought"], 50)
        self.assertEqual(summary["saved_local"], 1000 + 4000 + 2000)

    def test_ten_and_savings_have_separate_usd_sleeves_and_rates(self):
        db.add_income(
            self.conn, "2026-09-20", 100000, "job_20", "", 10000, 50000, 40000
        )
        db.add_fx(
            self.conn,
            "2026-09-21",
            "ten",
            9000,
            100,
            "",
            to_pot="ten_usd",
            rate_milli=90000,
        )
        db.add_fx(
            self.conn,
            "2026-09-22",
            "savings",
            18200,
            200,
            "",
            to_pot="savings_usd",
            rate_milli=91000,
        )
        bals = db.balances(self.conn)
        self.assertEqual(bals["ten"], 1000)
        self.assertEqual(bals["ten_usd"], 100)
        self.assertEqual(bals["savings"], 21800)
        self.assertEqual(bals["savings_usd"], 200)
        self.assertEqual(bals["usd"], 0)
        rates = db.rate_history(self.conn)
        self.assertEqual([row["rate_milli"] for row in rates], [91000, 90000])

    def test_external_deposits_add_rub_and_usd_to_each_account(self):
        db.add_sleeve_deposit(
            self.conn, "2026-09-21", "ten", 5000, 100, 92500, "cash"
        )
        db.add_sleeve_deposit(
            self.conn, "2026-09-22", "savings", 7000, 200, 93000, "bank"
        )
        bals = db.balances(self.conn)
        self.assertEqual(bals["ten"], 5000)
        self.assertEqual(bals["ten_usd"], 100)
        self.assertEqual(bals["savings"], 7000)
        self.assertEqual(bals["savings_usd"], 200)

    def test_usd_sleeve_spending_and_categories(self):
        db.set_opening(self.conn, {"ten_usd": 1000, "savings_usd": 1000})
        with self.assertRaisesRegex(ValueError, "extra confirmation"):
            db.add_expense(
                self.conn, "2026-09-21", "ten_usd", 100, "food", "", False
            )
        db.add_expense(
            self.conn, "2026-09-21", "savings_usd", 100, "food", "", False
        )
        self.assertEqual(db.balances(self.conn)["savings_usd"], 900)
        with self.assertRaisesRegex(ValueError, "category"):
            db.add_expense(
                self.conn, "2026-09-21", "savings_usd", 100, "random", "", False
            )

    def test_rate_must_match_conversion_amounts(self):
        db.set_opening(self.conn, {"savings": 10000})
        with self.assertRaisesRegex(ValueError, "does not match"):
            db.add_fx(
                self.conn,
                "2026-09-21",
                "savings",
                9000,
                100,
                "",
                to_pot="savings_usd",
                rate_milli=80000,
            )

    def test_existing_database_is_migrated_without_losing_fx(self):
        legacy_path = Path(self.tmp.name) / "legacy.sqlite"
        legacy = sqlite3.connect(legacy_path)
        legacy.executescript(
            """
            CREATE TABLE fx_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_on TEXT NOT NULL,
                from_pot TEXT NOT NULL,
                local_cents INTEGER NOT NULL,
                usd_cents INTEGER NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            INSERT INTO fx_trades(
                occurred_on, from_pot, local_cents, usd_cents, note, created_at
            ) VALUES('2026-09-01', 'everyday', 9000, 100, '', '2026-09-01');
            """
        )
        legacy.commit()
        legacy.close()
        migrated = db.connect(legacy_path)
        row = migrated.execute("SELECT * FROM fx_trades").fetchone()
        self.assertEqual(row["to_pot"], "usd")
        self.assertEqual(row["rate_milli"], 90000)
        self.assertIn("ten_usd", db.opening_balances(migrated))
        self.assertIn("savings_usd", db.opening_balances(migrated))
        self.assertIn("daughter_usd", db.opening_balances(migrated))
        migrated.close()

    def test_daughter_account_has_separate_sleeves(self):
        db.add_sleeve_deposit(
            self.conn, "2026-09-21", "daughter", 3000, 50, 90000, "gift"
        )
        bals = db.balances(self.conn)
        self.assertEqual(bals["daughter"], 3000)
        self.assertEqual(bals["daughter_usd"], 50)
        db.add_fx(
            self.conn,
            "2026-09-22",
            "daughter",
            1800,
            20,
            "",
            to_pot="daughter_usd",
            rate_milli=90000,
        )
        bals = db.balances(self.conn)
        self.assertEqual(bals["daughter"], 1200)
        self.assertEqual(bals["daughter_usd"], 70)
        db.add_expense(
            self.conn, "2026-09-23", "daughter", 200, "kids", "toy", False
        )
        self.assertEqual(db.balances(self.conn)["daughter"], 1000)

    def test_excluded_accounts_persist_and_toggle(self):
        self.assertEqual(db.excluded_accounts(self.conn), set())
        db.toggle_excluded_account(self.conn, "daughter")
        db.toggle_excluded_account(self.conn, "ten")
        self.assertEqual(db.excluded_accounts(self.conn), {"daughter", "ten"})
        db.toggle_excluded_account(self.conn, "daughter")
        self.assertEqual(db.excluded_accounts(self.conn), {"ten"})
        self.conn.commit()
        again = db.connect(self.path)
        self.assertEqual(db.excluded_accounts(again), {"ten"})
        again.close()
        with self.assertRaises(ValueError):
            db.toggle_excluded_account(self.conn, "nope")

    def test_month_saved_details_lists_all_parts(self):
        db.add_income(
            self.conn, "2026-09-05", 10000, "job_5", "", 1000, 5000, 4000
        )
        db.add_transfer(self.conn, "2026-09-10", "daughter", 2000, "")
        db.add_fx(self.conn, "2026-09-12", "everyday", 3000, 30, "")
        items = db.month_saved_details(
            self.conn, "2026-09-01", "2026-09-30"
        )
        kinds = {item["kind"] for item in items}
        self.assertEqual(kinds, {"income_ten", "income_savings", "transfer", "usd_buy"})
        self.assertEqual(
            sum(item["amount_cents"] for item in items),
            1000 + 4000 + 2000 + 3000,
        )
        ten_only = db.month_ten_details(self.conn, "2026-09-01", "2026-09-30")
        self.assertEqual(len(ten_only), 1)
        self.assertEqual(ten_only[0]["amount_cents"], 1000)

    def test_monthly_flow_history_accumulates(self):
        db.add_income(
            self.conn, "2026-08-20", 10000, "job_20", "", 1000, 5000, 4000
        )
        db.add_income(
            self.conn, "2026-09-20", 20000, "job_20", "", 2000, 8000, 10000
        )
        db.add_expense(
            self.conn, "2026-09-21", "everyday", 1500, "food", "", False
        )
        history = {row["ym"]: row for row in db.monthly_flow_history(self.conn)}
        self.assertIn("2026-08", history)
        self.assertIn("2026-09", history)
        aug, sep = history["2026-08"], history["2026-09"]
        self.assertEqual(aug["ym"], "2026-08")
        self.assertEqual(aug["ten"], 1000)
        self.assertEqual(aug["ten_cum"], 1000)
        self.assertEqual(sep["ten"], 2000)
        self.assertEqual(sep["ten_cum"], 3000)
        self.assertEqual(sep["spent_local"], 1500)
        self.assertEqual(sep["spent_cum"], 1500)

    def test_transfer_moves_rub_from_everyday_to_savings(self):
        db.set_opening(self.conn, {"everyday": 10000})
        db.add_transfer(self.conn, "2026-09-21", "savings", 3000, "monthly top-up")
        db.add_transfer(self.conn, "2026-09-22", "ten", 1000, "")
        bals = db.balances(self.conn)
        self.assertEqual(bals["everyday"], 6000)
        self.assertEqual(bals["savings"], 3000)
        self.assertEqual(bals["ten"], 1000)
        summary = db.month_summary(self.conn, 2026, 9)
        self.assertEqual(summary["transferred"], 4000)
        self.assertEqual(summary["saved_local"], 4000)
        with self.assertRaisesRegex(ValueError, "Not enough"):
            db.add_transfer(self.conn, "2026-09-23", "daughter", 7000, "")
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            db.add_transfer(self.conn, "2026-09-23", "daughter", 0, "")

    def test_transfer_moves_savings_back_to_everyday(self):
        db.set_opening(self.conn, {"savings": 8000, "everyday": 1000})
        db.add_transfer(
            self.conn, "2026-09-21", "everyday", 3000, "cover groceries", from_pot="savings"
        )
        bals = db.balances(self.conn)
        self.assertEqual(bals["savings"], 5000)
        self.assertEqual(bals["everyday"], 4000)
        summary = db.month_summary(self.conn, 2026, 9)
        self.assertEqual(summary["transferred"], -3000)
        self.assertEqual(summary["saved_local"], -3000)
        with self.assertRaisesRegex(ValueError, "Not enough"):
            db.add_transfer(
                self.conn, "2026-09-22", "everyday", 6000, "", from_pot="savings"
            )

    def test_correction_adjusts_balance(self):
        db.set_opening(self.conn, {"everyday": 5000, "savings": 10000})
        db.add_correction(
            self.conn, "2026-09-21", "everyday", 500, "found cash"
        )
        db.add_correction(
            self.conn, "2026-09-22", "savings", -2000, "bank fee"
        )
        bals = db.balances(self.conn)
        self.assertEqual(bals["everyday"], 5500)
        self.assertEqual(bals["savings"], 8000)
        rows = db.list_corrections(self.conn, 2026, 9)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["delta_cents"], -2000)
        with self.assertRaisesRegex(ValueError, "matches the current balance"):
            db.add_correction(self.conn, "2026-09-23", "everyday", 0, "")

    def test_batch_rows_skip_blanks_and_keep_numbers(self):
        incomes = batch.income_rows(
            ["2026-09-01", "2026-09-02", "2026-09-03"],
            ["job_5", "extra", "job_20"],
            ["100.00", "", "50.00"],
            ["10.00", "", "5.00"],
            ["50.00", "", "20.00"],
            ["40.00", "", "25.00"],
            ["", "", "bonus"],
        )
        self.assertEqual([row[0] for row in incomes], [1, 3])
        self.assertEqual(incomes[1][7], "bonus")
        with self.assertRaisesRegex(ValueError, "at least one"):
            batch.income_rows(
                ["2026-09-01"], ["job_5"], [""], [""], [""], [""], [""]
            )
        expenses = batch.expense_rows(
            ["2026-09-01", "2026-09-02"],
            ["everyday", "everyday"],
            ["12.00", ""],
            ["food", "food"],
            ["lunch", ""],
        )
        self.assertEqual(len(expenses), 1)
        self.assertEqual(expenses[0][0], 1)

    def test_bank_screenshot_text_is_parsed_for_review(self):
        text = """
        Октябрь
        Вчера                         −4 877 ₽
        Елена К.                      −3 200 ₽
        Переводы
        Вкусно — и точка              −1 104 ₽
        Фастфуд
        Пятёрочка                     −129,99 ₽
        Супермаркеты
        8 октября                     −176 774 ₽
        Между своими счетами           20 000 ₽
        """
        rows = bank_ocr.parse_transactions(text, "2026-10-10")
        self.assertEqual([row["amount"] for row in rows], ["3200.00", "1104.00", "129.99"])
        self.assertEqual([row["occurred_on"] for row in rows], ["2026-10-09"] * 3)
        self.assertEqual(rows[1]["category"], "cafes")
        self.assertEqual(rows[2]["category"], "food")

    def test_misread_ruble_sign_is_not_joined_to_amount(self):
        text = "Вчера\nВкусно — и точка                -1104 2\nПятёрочка   —3 200 P  |\n"
        rows = bank_ocr.parse_transactions(text, "2026-10-10")
        self.assertEqual([row["amount"] for row in rows], ["1104.00", "3200.00"])

    def test_november_screenshot_keeps_perekrestok(self):
        text = """
        138 466 P                    249 598 P
        Траты                         Доходы
        4 ноября
        Пятёрочка                        -128,97 P
        Супермаркеты                   1латинум
        Себе в другой банк                -192 P
        Переводы                                 Black
        Перекрёсток                     -721,58 Р
        Супермаркеты                  Платинум
        Себе в другой банк           -10 297 P
        Переводы                        ++Цель
        ema Яндекс Доставка                -312 P
        Зноября
        """
        rows = bank_ocr.parse_transactions(text, "2026-11-08")
        self.assertEqual(
            [row["amount"] for row in rows],
            ["128.97", "192.00", "721.58", "10297.00", "312.00"],
        )
        perekrestok = rows[2]
        self.assertEqual(perekrestok["note"], "Перекрёсток")
        self.assertEqual(perekrestok["category"], "food")
        self.assertEqual(perekrestok["occurred_on"], "2026-11-04")
        self.assertEqual(rows[4]["category"], "transport")

    def test_kopeck_amount_is_kept_when_the_minus_is_lost_or_glued(self):
        text = "4 ноября\nПерекрёсток-721,58 Р\nПерекрёсток 721,58 Р\nПятёрочка -721,582\n"
        rows = bank_ocr.parse_transactions(text, "2026-11-08")
        self.assertEqual([row["amount"] for row in rows], ["721.58", "721.58", "721.58"])
        self.assertTrue(all(row["note"] == "Перекрёсток" or row["note"] == "Пятёрочка" for row in rows))

    def test_misread_day_heading_sets_the_date_and_day_totals_are_not_expenses(self):
        text = "4 ноября -11 651 Р\nЗноября\nМагнит -50\n"
        rows = bank_ocr.parse_transactions(text, "2026-11-08")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["amount"], "50.00")
        self.assertEqual(rows[0]["occurred_on"], "2026-11-03")
        self.assertEqual(rows[0]["category"], "food")

    def test_batch_expense_rolls_back_when_a_later_row_fails(self):
        db.set_opening(self.conn, {"everyday": 1000})
        self.conn.commit()
        with self.assertRaisesRegex(ValueError, "Not enough"):
            with db.session(self.path) as conn:
                db.add_expense(conn, "2026-09-04", "everyday", 600, "food", "", False)
                db.add_expense(conn, "2026-09-04", "everyday", 600, "food", "", False)
        self.conn.commit()
        self.assertEqual(db.balances(self.conn)["everyday"], 1000)

    def test_income_and_expense_can_be_deleted(self):
        income_id = db.add_income(
            self.conn, "2026-09-20", 10000, "job_20", "", 1000, 5000, 4000
        )
        expense_id = db.add_expense(
            self.conn, "2026-09-21", "everyday", 500, "food", "", False
        )
        db.delete_expense(self.conn, expense_id)
        self.assertIsNone(db.get_expense(self.conn, expense_id))
        self.assertEqual(db.balances(self.conn)["everyday"], 5000)
        db.delete_income(self.conn, income_id)
        self.assertIsNone(db.get_income(self.conn, income_id))
        self.assertEqual(db.balances(self.conn)["ten"], 0)

        blocked_id = db.add_income(
            self.conn, "2026-09-22", 10000, "job_20", "", 1000, 5000, 4000
        )
        db.add_expense(
            self.conn, "2026-09-23", "everyday", 4500, "food", "", False
        )
        with self.assertRaisesRegex(ValueError, "negative"):
            db.delete_income(self.conn, blocked_id)

    def test_income_and_expense_can_be_edited(self):
        income_id = db.add_income(
            self.conn, "2026-09-20", 10000, "job_20", "pay", 1000, 5000, 4000
        )
        expense_id = db.add_expense(
            self.conn, "2026-09-21", "everyday", 500, "food", "lunch", False
        )
        db.update_income(
            self.conn, income_id, "2026-09-20", 12000, "extra", "bonus", 1200, 4800, 6000
        )
        row = db.get_income(self.conn, income_id)
        self.assertEqual(row["gross_cents"], 12000)
        self.assertEqual(row["source"], "extra")
        self.assertEqual(row["ten_cents"], 1200)
        self.assertEqual(row["savings_cents"], 6000)
        db.update_expense(
            self.conn, expense_id, "2026-09-22", "everyday", 800, "cafes", "dinner", False
        )
        spent = db.get_expense(self.conn, expense_id)
        self.assertEqual(spent["amount_cents"], 800)
        self.assertEqual(spent["category"], "cafes")
        self.assertEqual(spent["occurred_on"], "2026-09-22")
        self.assertEqual(db.balances(self.conn)["everyday"], 4000)
        with self.assertRaisesRegex(ValueError, "negative"):
            db.update_income(
                self.conn, income_id, "2026-09-20", 100, "extra", "", 10, 90, 0
            )

    def test_cashflow_plot_steps_and_holds_to_today(self):
        plot = charts.cashflow_plot(
            [
                {
                    "day": 4,
                    "kind": "income",
                    "label": "Job",
                    "delta_cents": 10_000_00,
                    "href": "/income/1",
                    "title": "Job",
                },
                {
                    "day": 4,
                    "kind": "expense",
                    "label": "Food",
                    "delta_cents": -72_158,
                    "href": "/expense/1",
                    "title": "Food",
                },
            ],
            last_day=30,
            end_day=8,
            month=11,
            currency="RUB",
            format_money=format_money,
        )
        self.assertIsNotNone(plot)
        self.assertEqual(plot["end_cents"], 10_000_00 - 72_158)
        self.assertEqual(plot["tone"], "up")
        self.assertTrue(plot["line_path"].startswith("M "))
        self.assertIn("H ", plot["line_path"])
        self.assertIn("V ", plot["line_path"])
        self.assertTrue(plot["area_path"].endswith("Z"))
        self.assertEqual(plot["events"][1]["when"], "4 Nov")
        self.assertEqual(plot["scrub"][0]["kind"], "start")
        self.assertEqual(plot["scrub"][0]["cum_cents"], 0)
        self.assertGreaterEqual(len(plot["x_ticks"]), 2)
        self.assertEqual(plot["x_ticks"][0]["day"], 1)
        self.assertEqual(plot["x_ticks"][-1]["day"], 8)
        self.assertGreater(plot["end_x"], plot["events"][-1]["x"])
        self.assertLess(plot["events"][0]["y"], plot["scrub"][0]["y"])
        self.assertGreater(plot["events"][1]["y"], plot["events"][0]["y"])

    def test_cashflow_plot_is_down_when_spending_exceeds_income(self):
        plot = charts.cashflow_plot(
            [
                {
                    "day": 2,
                    "kind": "expense",
                    "label": "Rent",
                    "delta_cents": -50_000_00,
                    "href": "/expense/2",
                    "title": "Rent",
                }
            ],
            last_day=30,
            end_day=30,
            month=11,
            currency="RUB",
            format_money=format_money,
        )
        self.assertEqual(plot["tone"], "down")
        self.assertTrue(plot["end_change"].startswith("-"))
        self.assertGreater(plot["end_x"], plot["events"][0]["x"])


if __name__ == "__main__":
    unittest.main()
