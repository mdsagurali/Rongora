from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand
from django.db.models import Sum

from apps.wallet.models import LedgerEntry, Withdrawal, Statement


ZERO = Decimal("0.00")
TZ = ZoneInfo("Asia/Dhaka")


class Command(BaseCommand):
    help = (
        "Read-only audit of wallet ledger, withdrawals and monthly statements."
    )

    def add_arguments(self, parser):
        parser.add_argument("--vendor-id", type=int, default=None)
        parser.add_argument("--max-issues", type=int, default=100)

    def handle(self, *args, **options):
        vendor_id = options["vendor_id"]
        max_issues = max(1, options["max_issues"])

        self.issues = []
        self.checked = {
            "ledger_entries": 0,
            "withdrawals": 0,
            "statements": 0,
        }

        entries = LedgerEntry.objects.select_related(
            "vendor",
            "order_item__product",
            "order_item__order",
            "return_request__order_item__product",
            "withdrawal__vendor",
        )

        withdrawals = Withdrawal.objects.select_related(
            "vendor",
            "reviewed_by",
        )

        statements = Statement.objects.select_related("vendor")

        if vendor_id is not None:
            entries = entries.filter(vendor_id=vendor_id)
            withdrawals = withdrawals.filter(vendor_id=vendor_id)
            statements = statements.filter(vendor_id=vendor_id)

        self.stdout.write("Starting READ-ONLY wallet integrity audit...")
        self.stdout.write("No financial records will be modified.")
        self.stdout.write("")

        # Build debit index once, avoiding one query per withdrawal.
        debit_rows = (
            LedgerEntry.objects.filter(
                entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
            )
            .values("withdrawal_id")
            .annotate(total=Sum("amount"))
        )
        debit_totals = {
            row["withdrawal_id"]: row["total"]
            for row in debit_rows
        }

        # Count debit rows separately to detect duplicate legacy records.
        from django.db.models import Count

        debit_counts = {
            row["withdrawal_id"]: row["count"]
            for row in LedgerEntry.objects.filter(
                entry_type=LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
                withdrawal__isnull=False,
            ).values("withdrawal_id").annotate(count=Count("id"))
        }

        self.audit_ledger(entries)
        self.audit_withdrawals(withdrawals, debit_totals, debit_counts)
        self.audit_statements(statements, vendor_id)

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("========== AUDIT SUMMARY =========="))
        self.stdout.write(f"Ledger entries checked: {self.checked['ledger_entries']}")
        self.stdout.write(f"Withdrawals checked:    {self.checked['withdrawals']}")
        self.stdout.write(f"Statements checked:     {self.checked['statements']}")
        self.stdout.write(f"Total issues found:     {len(self.issues)}")

        if self.issues:
            self.stdout.write("")
            self.stdout.write(self.style.WARNING("========== ISSUES =========="))
            for issue in self.issues[:max_issues]:
                self.stdout.write(f"[{issue['category']}] {issue['message']}")

            remaining = len(self.issues) - max_issues
            if remaining > 0:
                self.stdout.write(f"... and {remaining} more issue(s).")

            self.stdout.write("")
            self.stdout.write(
                self.style.WARNING(
                    "Audit found discrepancies. No automatic repair was performed."
                )
            )
        else:
            self.stdout.write("")
            self.stdout.write(
                self.style.SUCCESS(
                    "No inconsistencies detected by the implemented checks."
                )
            )

    def add_issue(self, category, message):
        self.issues.append({
            "category": category,
            "message": message,
        })

    def audit_ledger(self, entries):
        self.stdout.write("Checking ledger entries...")

        valid_types = {
            LedgerEntry.EntryType.SALE_CREDIT,
            LedgerEntry.EntryType.COMMISSION,
            LedgerEntry.EntryType.RETURN_DEBIT,
            LedgerEntry.EntryType.COMMISSION_REVERSAL,
            LedgerEntry.EntryType.WITHDRAWAL_DEBIT,
        }

        for entry in entries.iterator(chunk_size=500):
            self.checked["ledger_entries"] += 1
            prefix = f"Ledger #{entry.pk}"

            if entry.amount <= ZERO:
                self.add_issue("LEDGER", f"{prefix}: amount is not positive.")

            if entry.entry_type not in valid_types:
                self.add_issue(
                    "LEDGER",
                    f"{prefix}: unknown entry type '{entry.entry_type}'.",
                )
                continue

            if entry.entry_type in {
                LedgerEntry.EntryType.SALE_CREDIT,
                LedgerEntry.EntryType.COMMISSION,
            }:
                if not entry.order_item_id:
                    self.add_issue(
                        "LEDGER",
                        f"{prefix}: {entry.entry_type} has no order item.",
                    )
                elif entry.order_item.product.vendor_id != entry.vendor_id:
                    self.add_issue(
                        "LEDGER",
                        f"{prefix}: vendor does not match order item's product vendor.",
                    )

                if entry.return_request_id or entry.withdrawal_id:
                    self.add_issue(
                        "LEDGER",
                        f"{prefix}: sale/commission entry has an unrelated link.",
                    )

            elif entry.entry_type in {
                LedgerEntry.EntryType.RETURN_DEBIT,
                LedgerEntry.EntryType.COMMISSION_REVERSAL,
            }:
                if not entry.return_request_id:
                    self.add_issue(
                        "LEDGER",
                        f"{prefix}: return reversal has no return request.",
                    )
                else:
                    return_request = entry.return_request

                    if not entry.order_item_id:
                        self.add_issue(
                            "LEDGER",
                            f"{prefix}: return reversal has no order item.",
                        )
                    elif entry.order_item_id != return_request.order_item_id:
                        self.add_issue(
                            "LEDGER",
                            f"{prefix}: order item does not match its return request.",
                        )

                    if (
                        return_request.order_item.product.vendor_id
                        != entry.vendor_id
                    ):
                        self.add_issue(
                            "LEDGER",
                            f"{prefix}: vendor does not match returned item's vendor.",
                        )

                    if return_request.status != return_request.Status.COMPLETED:
                        self.add_issue(
                            "LEDGER",
                            f"{prefix}: reversal exists for a non-completed return.",
                        )

                    original_type = (
                        LedgerEntry.EntryType.SALE_CREDIT
                        if entry.entry_type == LedgerEntry.EntryType.RETURN_DEBIT
                        else LedgerEntry.EntryType.COMMISSION
                    )

                    original = LedgerEntry.objects.filter(
                        order_item_id=return_request.order_item_id,
                        entry_type=original_type,
                    ).first()

                    if original is None:
                        self.add_issue(
                            "LEDGER",
                            f"{prefix}: original {original_type} entry is missing.",
                        )
                    elif original.vendor_id != entry.vendor_id:
                        self.add_issue(
                            "LEDGER",
                            f"{prefix}: vendor differs from original earning entry.",
                        )
                    elif original.amount != entry.amount:
                        self.add_issue(
                            "LEDGER",
                            f"{prefix}: amount differs from original {original_type}.",
                        )

                if entry.withdrawal_id:
                    self.add_issue(
                        "LEDGER",
                        f"{prefix}: return reversal has a withdrawal link.",
                    )

            elif entry.entry_type == LedgerEntry.EntryType.WITHDRAWAL_DEBIT:
                if not entry.withdrawal_id:
                    self.add_issue(
                        "LEDGER",
                        f"{prefix}: withdrawal debit has no withdrawal record.",
                    )
                else:
                    withdrawal = entry.withdrawal

                    if withdrawal.vendor_id != entry.vendor_id:
                        self.add_issue(
                            "LEDGER",
                            f"{prefix}: vendor differs from linked withdrawal.",
                        )

                    if withdrawal.amount != entry.amount:
                        self.add_issue(
                            "LEDGER",
                            f"{prefix}: amount differs from linked withdrawal.",
                        )

                    if withdrawal.status != Withdrawal.Status.PAID:
                        self.add_issue(
                            "LEDGER",
                            f"{prefix}: debit exists but withdrawal is not PAID.",
                        )

                if entry.order_item_id or entry.return_request_id:
                    self.add_issue(
                        "LEDGER",
                        f"{prefix}: withdrawal debit has unrelated links.",
                    )

    def audit_withdrawals(self, withdrawals, debit_totals, debit_counts):
        self.stdout.write("Checking withdrawal state and payout ledger...")

        for withdrawal in withdrawals.iterator(chunk_size=500):
            self.checked["withdrawals"] += 1
            prefix = f"Withdrawal #{withdrawal.pk}"

            debit_count = debit_counts.get(withdrawal.pk, 0)
            debit_amount = debit_totals.get(withdrawal.pk) or ZERO

            if withdrawal.status == Withdrawal.Status.PAID:
                if debit_count != 1:
                    self.add_issue(
                        "WITHDRAWAL",
                        f"{prefix}: PAID withdrawal has {debit_count} debit entries; expected exactly 1.",
                    )

                if debit_amount != withdrawal.amount:
                    self.add_issue(
                        "WITHDRAWAL",
                        f"{prefix}: debit total {debit_amount} does not equal withdrawal amount {withdrawal.amount}.",
                    )

                if not withdrawal.paid_at:
                    self.add_issue(
                        "WITHDRAWAL",
                        f"{prefix}: PAID status has no paid_at timestamp.",
                    )

                if not withdrawal.payout_reference.strip():
                    self.add_issue(
                        "WITHDRAWAL",
                        f"{prefix}: PAID status has no payout reference.",
                    )

            else:
                if debit_count:
                    self.add_issue(
                        "WITHDRAWAL",
                        f"{prefix}: non-PAID status '{withdrawal.status}' has {debit_count} debit entry/entries.",
                    )

                if withdrawal.paid_at:
                    self.add_issue(
                        "WITHDRAWAL",
                        f"{prefix}: non-PAID status has a paid_at timestamp.",
                    )

                if withdrawal.payout_reference.strip():
                    self.add_issue(
                        "WITHDRAWAL",
                        f"{prefix}: non-PAID status has a payout reference.",
                    )

            if withdrawal.status in {
                Withdrawal.Status.APPROVED,
                Withdrawal.Status.REJECTED,
                Withdrawal.Status.PAID,
            }:
                if not withdrawal.reviewed_at or not withdrawal.reviewed_by_id:
                    self.add_issue(
                        "WITHDRAWAL",
                        f"{prefix}: reviewed status lacks reviewer or reviewed_at.",
                    )

            if (
                withdrawal.status == Withdrawal.Status.REJECTED
                and not withdrawal.rejection_reason.strip()
            ):
                self.add_issue(
                    "WITHDRAWAL",
                    f"{prefix}: REJECTED withdrawal has no rejection reason.",
                )

    def audit_statements(self, statements, vendor_id):
        self.stdout.write("Checking statement totals against ledger...")

        for statement in statements.iterator(chunk_size=200):
            self.checked["statements"] += 1
            prefix = f"Statement #{statement.pk}"

            if statement.period_start > statement.period_end:
                self.add_issue(
                    "STATEMENT",
                    f"{prefix}: invalid period range.",
                )
                continue

            start_at = datetime.combine(
                statement.period_start,
                time.min,
                tzinfo=TZ,
            )
            end_at = datetime.combine(
                statement.period_end + timedelta(days=1),
                time.min,
                tzinfo=TZ,
            )

            base = LedgerEntry.objects.filter(vendor_id=statement.vendor_id)

            previous = base.filter(created_at__lt=start_at)
            period = base.filter(
                created_at__gte=start_at,
                created_at__lt=end_at,
            )

            def total(queryset, entry_type):
                return (
                    queryset.filter(entry_type=entry_type)
                    .aggregate(value=Sum("amount"))["value"]
                    or ZERO
                )

            expected_opening = (
                total(previous, LedgerEntry.EntryType.SALE_CREDIT)
                - total(previous, LedgerEntry.EntryType.RETURN_DEBIT)
                - total(previous, LedgerEntry.EntryType.WITHDRAWAL_DEBIT)
            )

            vendor_credits = total(
                period, LedgerEntry.EntryType.SALE_CREDIT
            )
            commission = total(
                period, LedgerEntry.EntryType.COMMISSION
            )
            commission_reversed = total(
                period, LedgerEntry.EntryType.COMMISSION_REVERSAL
            )
            return_deductions = total(
                period, LedgerEntry.EntryType.RETURN_DEBIT
            )
            withdrawals = total(
                period, LedgerEntry.EntryType.WITHDRAWAL_DEBIT
            )

            expected = {
                "opening_balance": expected_opening,
                "sales_earnings": vendor_credits + commission,
                "commission_deducted": commission,
                "commission_reversed": commission_reversed,
                "return_deductions": return_deductions,
                "withdrawals": withdrawals,
                "closing_balance": (
                    expected_opening
                    + vendor_credits
                    - return_deductions
                    - withdrawals
                ),
            }

            for field, expected_value in expected.items():
                actual_value = getattr(statement, field)
                if actual_value != expected_value:
                    self.add_issue(
                        "STATEMENT",
                        f"{prefix}: {field} is {actual_value}; ledger-derived value is {expected_value}.",
                    )
