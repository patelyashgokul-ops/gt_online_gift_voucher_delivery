from datetime import timedelta

from psycopg2.errors import UniqueViolation

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tools import mute_logger

from .common import GiftCase


class TestDelivery(GiftCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enable()

    def test_08_purchase(self):
        day = fields.Date.today() + timedelta(days=2)
        record = self.purchase(mode="scheduled", day=day)
        self.assertEqual(record.state, "awaiting_payment")
        self.assertEqual(record.requested_at.date(), day)
        self.assertEqual(record.requested_at.hour, 9)
        self.assertEqual(record.line_id, self.line)
        self.assertEqual(record.original_amount, self.line.price_total)
        self.assertFalse(record.card_id or record.sent_at or record.effective_at)
        self.assertEqual(record.message, "Private <b>gift</b>")
        self.site.gt_gift_timezone = "Asia/Tokyo"
        self.assertEqual(record.timezone, "UTC")
        with self.assertRaises(ValidationError):
            self.line.product_uom_qty = 2
        with self.assertRaises(ValidationError):
            line = self.new_line()
            line.product_uom_qty = 2
            self.purchase(line)

    def test_09_email(self):
        for email in ("bad", "a@b", "x..y@example.org", "a@b.co\r\nBcc:x@y.co", "x@-bad.com"):
            with self.assertRaises(ValidationError):
                self.purchase(email=email)

    def test_10_required(self):
        for vals in ({"sender": " "}, {"recipient": ""}, {"email": False},
                     {"mode": "scheduled"}, {"mode": "later"}):
            with self.assertRaises(ValidationError):
                self.purchase(**vals)

    def test_11_past(self):
        with self.assertRaises(ValidationError):
            self.purchase(mode="scheduled", day=fields.Date.today() - timedelta(days=1))

    @mute_logger("odoo.sql_db")
    def test_15_unique_line(self):
        self.purchase()
        with self.assertRaises(ValidationError):
            self.purchase()
        other = self.purchase(self.new_line())
        with self.assertRaises(UniqueViolation), self.env.cr.savepoint():
            self.env.cr.execute("UPDATE gt_gift_delivery SET line_id=%s WHERE id=%s",
                                (self.line.id, other.id))

    @mute_logger("odoo.sql_db")
    def test_16_unique_card(self):
        records = self.purchase() | self.purchase(self.new_line())
        card = self.env["loyalty.card"].with_context(loyalty_no_mail=True).create({
            "active": False, "code": "INACTIVE-TEST-FIXTURE", "program_id": self.program.id,
            "order_id": self.order.id,
        })
        with self.assertRaises(UniqueViolation), self.env.cr.savepoint():
            self.env.cr.execute("UPDATE gt_gift_delivery SET card_id=%s WHERE id IN %s",
                                (card.id, tuple(records.ids)))

    def test_22_audit(self):
        log = self.purchase().log_ids.ensure_one()
        self.assertEqual(log.description, "Purchase recorded. Awaiting payment.")
        self.assertEqual(log.new_state, "awaiting_payment")
        self.assertFalse(log.attempt_ref or log.previous_state)

    def test_25_no_operations(self):
        def counts():
            return [self.env[m].search_count([]) for m in ("mail.mail", "payment.transaction", "loyalty.card")]
        before = counts()
        record = self.purchase()
        self.assertFalse(record.mail_id or record.attempt_count)
        self.assertEqual(counts(), before)

    def test_28_lengths(self):
        for key, limit in (("recipient", 120), ("sender", 120), ("message", 1000), ("email", 254)):
            with self.assertRaises(ValidationError):
                self.purchase(**{key: "a" * (limit + 1)})

    def test_29_value_currency(self):
        for price in (0, -50):
            with self.assertRaises(ValidationError):
                self.line.price_unit = price
                self.purchase()
        with self.assertRaises(ValidationError):
            self.program.currency_id = self.env.ref("base.EUR")
            self.purchase()

    def test_30_no_public_flow(self):
        self.assertFalse(self.line.gt_gift_delivery_ids)
        self.assertFalse(self.order.copy().order_line.gt_gift_delivery_ids)
        for action in ("action_send", "action_retry", "action_release", "action_resend"):
            self.assertFalse(hasattr(self.delivery, action))
