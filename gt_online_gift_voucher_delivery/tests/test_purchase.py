from datetime import timedelta
from uuid import uuid4
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError

from .common import GiftCase


class TestPurchase(GiftCase):
    def setUp(self):
        super().setUp()
        self.line.unlink()
        self.product.write({"is_published": True, "list_price": 50, "taxes_id": [Command.clear()]})
        self.enable()
        self.order = self.order.sudo()
        self.data = dict(recipient="Emma", sender="John", email="emma@example.test",
                         message="Happy Birthday!", mode="immediate", day="")
        self.provider = self.env.ref("payment.payment_provider_demo")
        if self.env.ref("base.module_payment_demo").state != "installed":
            self.skipTest("Install payment_demo in the isolated integration database")
        self.provider.is_live = False

    def add(self, key=None, product=None, **kwargs):
        product = product or self.gift
        result = self.order._cart_add(product.id, gt_gift={**self.data, **kwargs},
                                      gt_intent=key or uuid4().hex)
        return self.order.order_line.filtered(lambda l: l.id == result["line_id"])

    def payment(self, amount=None, **values):
        return self.env["payment.transaction"].sudo().with_context(payment_safe_write=True).create({
            "provider_id": self.provider.id,
            "payment_method_id": self.env.ref("payment_demo.payment_method_demo").id,
            "reference": uuid4().hex, "amount": self.order.amount_total if amount is None else amount,
            "currency_id": self.order.currency_id.id, "operation": "online_direct",
            "partner_id": self.order.partner_invoice_id.id, "sale_order_ids": [Command.set(self.order.ids)],
            **values,
        })

    def paid(self, tx):
        tx._process({"simulated_state": "done"})
        tx._post_process()

    def test_demo(self):
        hundred = self.gift.copy({"list_price": 100, "is_published": True})
        self.program.rule_ids.product_ids |= hundred
        hundred.product_tmpl_id.gt_gift_delivery_enabled = True
        self.ordinary.write({"list_price": 30, "taxes_id": [Command.clear()], "is_published": True})
        self.order._cart_add(self.ordinary.product_variant_id.id)
        emma = self.add(product=hundred, mode="scheduled", day=str(fields.Date.today() + timedelta(days=5)))
        david = self.add(recipient="David", email="david@example.test", message="Congratulations!")
        self.assertEqual(self.order.amount_total, 180)
        self.assertNotIn(self.program, self.order.coupon_point_ids.coupon_id.program_id)
        self.assertFalse(self.env["loyalty.card"].search([("order_id", "=", self.order.id), ("program_id", "=", self.program.id)]))
        tx = self.payment()
        self.assertEqual(len(self.order.gt_deliveries), 2)
        self.assertFalse(self.order.gt_deliveries.card_id)
        self.paid(tx)
        deliveries = self.order.gt_deliveries
        self.assertEqual(deliveries.mapped("state"), ["scheduled"] * 2)
        self.assertEqual(emma.gt_gift_delivery_ids.native_balance, 100)
        self.assertEqual(david.gt_gift_delivery_ids.native_balance, 50)
        self.assertEqual(emma.gt_gift_delivery_ids.requested_at, emma.gt_gift_delivery_ids.effective_at)
        cards = deliveries.card_id
        self.assertEqual(len(cards), 2)
        self.assertFalse(cards.filtered("active"))
        self.assertNotIn(self.program, self.order.coupon_point_ids.coupon_id.program_id)
        self.assertFalse(self.env["loyalty.card"].search([("order_id", "=", self.order.id), ("program_id", "=", self.program.id)]))
        self.assertFalse(self.env["mail.mail"].search([
            ("model", "=", "loyalty.card"), ("res_id", "in", cards.ids)]))
        logs = deliveries.log_ids
        tx._post_process()
        self.assertEqual(self.order.gt_deliveries.card_id, cards)
        self.assertEqual(self.order.gt_deliveries.log_ids, logs)
        self.assertFalse(self.order.copy().gt_deliveries)

    def test_independent(self):
        key = uuid4().hex
        a = self.add(key)
        self.assertEqual(self.add(key), a)
        b = self.add()
        self.assertNotEqual(a, b)
        self.order._gt_edit(a.id, 1, dict(self.data, recipient="李", message="<b>🎁</b>"))
        self.assertEqual(b.gt_details, self.data)
        self.assertEqual(a.gt_details["recipient"], "李")
        with self.assertRaises(ValidationError):
            self.order._gt_edit(a.id, 1, self.data)
        with self.assertRaises(ValidationError):
            self.order._cart_update_line_quantity(a.id, 2)
        with self.assertRaises(ValidationError):
            a.price_unit = 999
        self.order._cart_update_line_quantity(a.id, 0)
        self.assertFalse(a.exists())
        with self.assertRaises(ValidationError):
            self.add(key)
        self.assertFalse(self.order.gt_deliveries)

    def test_checkout_repricing(self):
        line = self.add()
        self.order._update_cart_taxes_and_prices()
        self.assertEqual(line.price_total, 50)
        with self.assertRaises(ValidationError):
            line.discount = 10
        self.assertEqual(line.price_total, 50)
        self.payment()
        with self.assertRaises(ValidationError):
            line.price_unit = 55

    def test_report_and_portal(self):
        self.add()
        self.paid(self.payment())
        card = self.order.gt_deliveries.card_id
        self.assertFalse(self.order._get_loyalty_data())
        for report in ("loyalty.report_gift_card", "loyalty.report_loyalty_card"):
            with self.assertRaises(AccessError):
                self.env["ir.actions.report"].sudo()._render_qweb_html(report, card.ids)
        html = self.env["ir.qweb"].sudo()._render("sale_loyalty.sale_purchased_gift_card", {"order": self.order})
        self.assertNotIn(card.code, html)
        self.assertFalse(card.with_user(self.env.ref("base.user_admin")).with_context(active_test=False).search([
            ("id", "=", card.id)]))

    def test_invalid(self):
        for values in [dict(email="bad"), dict(email="a@b.test\r\nX:y"), dict(message="x"*1001),
                       dict(mode="scheduled", day="2001-01-01"), dict(amount=70)]:
            with self.assertRaises(ValidationError):
                self.add(**values)
        with self.assertRaises(ValidationError):
            self.order._cart_add(self.gift.id)
        with patch.dict("os.environ", {"GT_GIFT_TEST_DB": ""}):
            self.assertFalse(self.product._gt_offer(self.site))
            with self.assertRaises(ValidationError):
                self.add()
        line = self.add()
        with self.assertRaises(ValidationError):
            self.order._gt_edit(line.id + 1, 1, self.data)
        self.product.is_published = False
        with self.assertRaises(ValidationError):
            self.payment()

    def test_states(self):
        self.add()
        tx = self.payment()
        for state in ("pending", "authorized", "error", "cancel"):
            tx.write({"state": state})
            self.order._gt_reconcile()
            self.assertFalse(self.order.gt_deliveries.card_id)
            self.assertEqual(self.order.gt_deliveries.state, "awaiting_payment")
        self.order._action_cancel()
        self.assertEqual(self.order.gt_deliveries.state, "cancelled")

    def test_partial(self):
        self.add()
        self.paid(self.payment(25))
        self.assertEqual(self.order.gt_deliveries.state, "review")
        self.assertFalse(self.order.gt_deliveries.card_id)

    def test_split(self):
        self.add()
        a, b = self.payment(20), self.payment(30)
        for tx in (a, b):
            tx._process({"simulated_state": "done"})
        a._post_process()
        self.assertEqual(self.order.gt_deliveries.native_balance, 50)

    def test_no_capture(self):
        line = self.add()
        tx = self.payment()
        with self.assertRaises(ValidationError):
            self.order._gt_edit(line.id, 1, self.data)
        with self.assertRaises(ValidationError):
            line.unlink()
        self.order.action_confirm()
        self.assertFalse(self.order.gt_deliveries.card_id)
        tx.state = "done"
        self.order._gt_reconcile()
        self.assertEqual(self.order.gt_deliveries.state, "review")

    def test_drift_after_checkout(self):
        self.add()
        tx = self.payment()
        self.product.is_published = False
        self.paid(tx)
        self.assertEqual(self.order.gt_deliveries.state, "review")
        self.assertFalse(self.order.gt_deliveries.card_id)

    def test_cancel_before_capture(self):
        self.add()
        tx = self.payment()
        self.order._action_cancel()
        self.paid(tx)
        self.assertEqual(self.order.gt_deliveries.state, "review")
        self.assertFalse(self.order.gt_deliveries.card_id)

    def test_separate_program(self):
        other = self.gift.copy({"list_price": 45, "is_published": True})
        other.product_tmpl_id.gt_gift_delivery_enabled = False
        program = self.program.copy({"name": "Standard gifts"})
        program.rule_ids.product_ids = other
        self.add()
        self.order._cart_add(other.id)
        self.assertIn(program, self.order.coupon_point_ids.coupon_id.program_id)
        self.paid(self.payment())
        self.assertEqual(self.order.gt_deliveries.native_balance, 50)
        ordinary = self.order.coupon_point_ids.coupon_id.filtered(lambda c: c.program_id == program)
        self.assertTrue(ordinary.active)
        self.assertFalse(ordinary.gt_held)
        self.assertEqual(ordinary.points, 45)

    def test_embargo(self):
        self.add()
        self.paid(self.payment())
        card = self.order.gt_deliveries.card_id
        self.assertTrue(card.gt_held)
        self.assertFalse(self.env["loyalty.card"].sudo().search([("code", "=", card.code)]))
        self.assertEqual(self.order._get_real_points_for_coupon(card), 0)
        for fn in (card.action_coupon_send, card.action_coupon_share, card.action_unarchive,
                   lambda: self.order._apply_program_reward(self.program.reward_ids, card),
                   lambda: self.env["loyalty.history"].sudo().create({
                       "card_id": card.id, "used": 1, "description": "Blocked"}),
                   lambda: self.env.ref("loyalty.mail_template_gift_card").sudo()._render_field("body_html", card.ids)):
            with self.assertRaises(AccessError):
                fn()
        self.assertFalse(any(card.code in log.description for log in self.order.gt_deliveries.log_ids))
        self.order._action_cancel()
        self.assertEqual(self.order.gt_deliveries.state, "review")
        self.assertEqual(card.points, 50)

    def test_refund(self):
        self.add()
        tx = self.payment()
        self.paid(tx)
        tx._create_child_transaction(50, is_refund=True)
        self.assertEqual(self.order.gt_deliveries.state, "review")
        self.assertFalse(self.order.gt_deliveries.card_id.active)

    def test_rollback(self):
        self.add()
        self.add()
        tx = self.payment()
        tx._process({"simulated_state": "done"})
        self.order.action_confirm()
        cls = type(self.order.gt_deliveries)
        bind = cls._gt_bind

        def fail_second(delivery):
            bind(delivery)
            if delivery == self.order.gt_deliveries.sorted("line_id")[-1]:
                raise ValidationError("Simulated rollback")

        with patch.object(cls, "_gt_bind", fail_second):
            self.order._gt_reconcile()
        self.assertFalse(self.order.gt_deliveries.card_id)
        self.assertEqual(set(self.order.gt_deliveries.mapped("state")), {"review"})
        self.assertFalse(self.env["loyalty.card"].with_context(active_test=False).search([
            ("program_id", "=", self.program.id), ("order_id", "=", self.order.id)]))

    def test_ambiguous(self):
        self.add()
        tx = self.payment()
        self.env["loyalty.card"].sudo().with_context(loyalty_no_mail=True).create({
            "program_id": self.program.id, "order_id": self.order.id, "active": False})
        self.paid(tx)
        self.assertEqual(self.order.gt_deliveries.state, "review")
        self.assertFalse(self.order.gt_deliveries.card_id)

    def test_terms(self):
        self.add()
        for overrides in [{"amount": 0}, {"amount": 55}, {"currency_id": self.env.ref("base.EUR").id},
                          {"operation": "offline"}]:
            with self.assertRaises(ValidationError):
                self.payment(**overrides)
        tx = self.payment()
        tx._process({"simulated_state": "done"})
        self.order.action_confirm()
        tx.amount = 15
        self.order._gt_reconcile()
        self.assertEqual(self.order.gt_deliveries.state, "review")

    def test_expiry(self):
        self.program.date_to = fields.Date.today() + timedelta(days=2)
        with self.assertRaises(ValidationError):
            self.add(mode="scheduled", day=str(fields.Date.today() + timedelta(days=3)))

    def test_late(self):
        day = str(fields.Date.today() + timedelta(days=1))
        self.add(mode="scheduled", day=day)
        tx = self.payment()
        requested = self.order.gt_deliveries.requested_at
        self.site.gt_gift_timezone = "Europe/Paris"
        late = requested + timedelta(hours=1)
        with patch.object(fields.Datetime, "now", return_value=late):
            self.paid(tx)
        self.assertEqual(self.order.gt_deliveries.effective_at, late)
        self.assertEqual(self.order.gt_deliveries.requested_at, requested)

    def test_website_and_company(self):
        self.product.website_id = self.site
        other = self.env["website"].create({"name": "Second", "company_id": self.company.id,
                                            "gt_gift_delivery_enabled": True})
        self.assertFalse(self.product._gt_offer(other))
        self.add()
        self.order.website_id = other
        with self.assertRaises(ValidationError):
            self.payment()


