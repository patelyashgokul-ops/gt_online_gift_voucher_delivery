from odoo import api, fields, models
from odoo.exceptions import ValidationError, UserError

from .embargo import _AWARD, _CANCEL
from .purchase import development


class Payment(models.Model):
    _inherit = "payment.transaction"

    gt_attempt = fields.Json(copy=False, groups="base.group_system")
    gt_capture = fields.Char(copy=False, groups="base.group_system")

    def _gt_identity(self):
        return [self.sale_order_ids.ids, self.company_id.id, self.currency_id.id, self.amount,
                self.provider_id.id, self.partner_id.id, self.reference, self.operation]

    @api.model_create_multi
    def create(self, vals_list):
        transactions = super().create(vals_list)
        for tx in transactions.sudo():
            if tx.gt_attempt or tx.gt_capture:
                raise ValidationError(self.env._("Invalid payment metadata."))
            if tx.source_transaction_id:
                for order in tx.source_transaction_id.sale_order_ids.filtered("gt_snapshot"):
                    order._gt_lock()
                    order._gt_review()
                continue
            for order in tx.sale_order_ids:
                if not (order.gt_snapshot or order._gt_lines()):
                    continue
                if (tx.sale_order_ids != order or tx.state != "draft" or tx.provider_code != "demo"
                        or (tx.provider_id.is_live or tx.is_live) or not development(self.env)
                        or tx.operation not in ("online_direct", "online_redirect", "online_token")
                        or tx.currency_id != order.currency_id or tx.company_id != order.company_id
                        or tx.partner_id != order.partner_invoice_id or tx.amount <= 0
                        or order.currency_id.compare_amounts(tx.amount, order.amount_total) > 0
                        or order.state == "cancel"):
                    raise ValidationError(self.env._("Only isolated native demo payments are supported."))
                order.with_company(order.company_id)._gt_freeze()
                super(Payment, tx.with_context(payment_safe_write=True)).write({"gt_attempt": tx._gt_identity()})
        return transactions

    def write(self, vals):
        if {"gt_attempt", "gt_capture"} & vals.keys():
            raise ValidationError(self.env._("Payment verification is internal."))
        return super().write(vals)

    def _process(self, payment_data):
        result = super()._process(payment_data)
        tx = self.sudo()
        if (tx.gt_attempt and tx.state == "done" and tx.provider_code == "demo"
                and not tx.provider_id.is_live and not tx.is_live and development(self.env)
                and tx.gt_attempt == tx._gt_identity() and tx.provider_reference):
            super(Payment, tx.with_context(payment_safe_write=True)).write({"gt_capture": tx.provider_reference})
        return result

    def _check_amount_and_confirm_order(self):
        # A paid quotation with changed terms must remain available for reconciliation.
        eligible = self
        for tx in self:
            for order in tx.sudo().sale_order_ids.filtered("gt_snapshot"):
                try:
                    order.with_company(order.company_id)._gt_recheck()
                except UserError:
                    eligible -= tx
                    break
        return super(Payment, eligible)._check_amount_and_confirm_order()

    def _post_process(self):
        result = super()._post_process()
        tx = self.sudo()
        orders = tx.sale_order_ids | tx.source_transaction_id.sale_order_ids
        for order in orders.filtered("gt_snapshot").sorted("id"):
            order.with_company(order.company_id)._gt_reconcile()
        return result


class PaidOrder(models.Model):
    _inherit = "sale.order"

    def _gt_review(self):
        for delivery in self.gt_deliveries.filtered(lambda d: d.state in ("scheduled", "awaiting_payment", "cancelled")):
            delivery._advance("review", reason=self.env._("Check payment, cancellation and native gift validity."))

    def _gt_paid(self):
        self.ensure_one()
        txs = self.transaction_ids
        done = txs.filtered(lambda t: t.state == "done")
        if (self.state != "sale" or not development(self.env) or not done or txs.child_transaction_ids
                or any(t.state in ("pending", "authorized") or t.operation == "refund" for t in txs)
                or len(set(done.mapped("gt_capture"))) != len(done)
                or any(not t.gt_capture or t.gt_capture != t.provider_reference
                       or t.sale_order_ids != self or t.source_transaction_id
                       or t.gt_attempt != t._gt_identity() or t.provider_code != "demo"
                       or t.provider_id.is_live or t.is_live or t.amount <= 0
                       or t.currency_id != self.currency_id or t.company_id != self.company_id
                       for t in done)
                or self.currency_id.compare_amounts(sum(done.mapped("amount")), self.amount_total)):
            return False
        self._gt_recheck()
        return True

    def _gt_reconcile(self):
        self._gt_lock()
        if not self.gt_snapshot:
            return
        if not self.transaction_ids.filtered(lambda t: t.state == "done"):
            if self.gt_deliveries.card_id:
                self._gt_review()
            return
        try:
            with self.env.cr.savepoint():
                if not self._gt_paid():
                    self._gt_review()
                    return
                deliveries = self.gt_deliveries
                cards = self.env["loyalty.card"].with_context(active_test=False).search([
                    ("order_id", "=", self.id), ("program_id", "in", deliveries.program_id.ids)])
                if set(cards.ids) != set(deliveries.card_id.ids) or any(d.state not in ("scheduled", "awaiting_payment")
                                                     for d in deliveries):
                    self._gt_review()
                    return
                for delivery in deliveries.sorted("line_id"):
                    delivery._gt_bind()
        except UserError:
            self._gt_review()

    def _action_cancel(self):
        for order in self.sudo().filtered("gt_deliveries").sorted("id"):
            order._gt_lock()
            if order.gt_deliveries.card_id or order.transaction_ids.filtered(lambda t: t.state == "done"):
                order._gt_review()
            else:
                for d in order.gt_deliveries.filtered(lambda d: d.state == "awaiting_payment"):
                    d._advance("cancelled", reason=self.env._("Unpaid order cancelled."))
        return super(PaidOrder, self.with_context(_gt_cancel=_CANCEL))._action_cancel()


class Delivery(models.Model):
    _inherit = "gt.gift.delivery"

    def _gt_bind(self):
        self.ensure_one()
        order = self.order_id
        now = fields.Datetime.now()
        due = max(now, self.requested_at)
        if (self.program_id != self.line_id._gt_check_value()
                or self.currency_id.compare_amounts(self.original_amount, self.line_id.price_total)
                or self.program_id.date_to and self.program_id.date_to < due.date()):
            raise ValidationError(self.env._("Invalid gift terms or expiry."))
        card = self.card_id
        if not card and self.state == "awaiting_payment":
            ctx = dict(allowed_company_ids=[self.company_id.id], loyalty_no_mail=True, _gt_award=_AWARD)
            card = self.env["loyalty.card"].with_context(ctx).create({
                "order_id": order.id, "program_id": self.program_id.id, "partner_id": False,
                "active": False, "gt_held": True,
            })
            history = self.env["loyalty.history"].with_context(ctx)
            history.create(history._get_history_lines_values(card, {
                "order_model": "sale.order", "order_id": order.id,
                "description": self.env._("Order %s", order.name),
            }, self.original_amount))
            self._advance("scheduled", card_id=card.id, effective_at=due)
        if (not card or not card.gt_held or card.active or card.order_id != order or card.partner_id
                or card.program_id != self.program_id or self.state != "scheduled"
                or card.expiration_date and card.expiration_date < due.date()
                or self.currency_id.compare_amounts(card.points, self.original_amount)):
            raise ValidationError(self.env._("Check native gift linkage."))


