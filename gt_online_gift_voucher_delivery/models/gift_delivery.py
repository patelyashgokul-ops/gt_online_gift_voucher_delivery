import math
import re
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

STATES = [
    ("awaiting_payment", "Awaiting Payment"), ("scheduled", "Scheduled"),
    ("queued", "Queued"), ("sent", "Sent"), ("failed", "Failed"),
    ("review", "Review"), ("cancelled", "Cancelled"),
]
TRANSITIONS = {
    "awaiting_payment": {"scheduled", "queued", "review", "cancelled"},
    "scheduled": {"queued", "review", "cancelled"},
    "queued": {"sent", "failed", "review"},
    "failed": {"scheduled", "queued", "review"},
    "sent": {"review"},
    "cancelled": {"review"},
}


def personalization(sender, recipient, email, message):
    for value, limit in ((sender, 120), (recipient, 120), (email, 254)):
        if (not isinstance(value, str) or not value.strip() or len(value) > limit
                or not value.isprintable()):
            raise ValidationError("Check sender, recipient and email length and characters.")
    if not isinstance(message, str) or len(message) > 1000 or "\x00" in message:
        raise ValidationError("Provide a plain text message of at most 1000 characters.")
    local, _, domain = email.rpartition("@")
    label = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
    if (len(local) > 64 or not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_\x60{|}~\-]+", local)
            or local.startswith(".") or local.endswith(".") or ".." in local
            or not re.fullmatch(rf"{label}(?:\.{label})+", domain)):
        raise ValidationError("Enter a single valid recipient email address.")
    return dict(sender_name=sender.strip(), recipient_name=recipient.strip(),
                recipient_email=email, message=message)


class GiftDelivery(models.Model):
    _name = "gt.gift.delivery"
    _description = "Gift Voucher Delivery"
    _order = "requested_at, id"
    _check_company_auto = True

    name = fields.Char("Reference", required=True, copy=False, index=True)
    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="restrict")
    website_id = fields.Many2one("website", required=True, check_company=True, ondelete="restrict")
    purchaser_id = fields.Many2one("res.partner", required=True, check_company=True, ondelete="restrict")
    order_id = fields.Many2one("sale.order", required=True, index=True, check_company=True, ondelete="restrict")
    line_id = fields.Many2one("sale.order.line", required=True, check_company=True, copy=False, ondelete="restrict")
    program_id = fields.Many2one("loyalty.program", required=True, check_company=True, ondelete="restrict")
    card_id = fields.Many2one("loyalty.card", check_company=True, copy=False, ondelete="restrict",
                              groups="base.group_system")
    sender_name = fields.Char(required=True)
    recipient_name = fields.Char(required=True)
    recipient_email = fields.Char(required=True)
    message = fields.Text("Personal message")
    mode = fields.Selection([("immediate", "Immediate"), ("scheduled", "Scheduled")], required=True)
    requested_date = fields.Date()
    timezone = fields.Char(required=True)
    local_hour = fields.Integer(required=True)
    horizon_days = fields.Integer(required=True)
    requested_at = fields.Datetime(required=True, index=True)
    effective_at = fields.Datetime(readonly=True)
    currency_id = fields.Many2one("res.currency", required=True, ondelete="restrict")
    original_amount = fields.Monetary("Purchased value", required=True, readonly=True)
    native_balance = fields.Float(compute="_compute_native", compute_sudo=True)
    native_expiry = fields.Date(compute="_compute_native", compute_sudo=True)
    has_card = fields.Boolean(compute="_compute_native", compute_sudo=True)
    state = fields.Selection(STATES, required=True, readonly=True, index=True, copy=False)
    last_attempt_at = fields.Datetime(readonly=True)
    sent_at = fields.Datetime("Last sent", readonly=True)
    attempt_count = fields.Integer(readonly=True)
    last_error = fields.Char(readonly=True)
    reason = fields.Char("Review or cancellation reason", readonly=True)
    mail_id = fields.Many2one("mail.mail", readonly=True, ondelete="set null", groups="base.group_system")
    log_ids = fields.One2many("gt.gift.delivery.log", "delivery_id", readonly=True)

    _line_unique = models.Constraint("UNIQUE(line_id)", "This line already has a delivery.")
    _reference_unique = models.Constraint("UNIQUE(name)", "Duplicate delivery reference.")
    _card_unique = models.Constraint("UNIQUE(card_id)", "This card already has a delivery.")
    _positive = models.Constraint("CHECK(original_amount > 0)", "A positive value is required.")

    @api.depends("card_id.points", "card_id.expiration_date")
    def _compute_native(self):
        for delivery in self:
            card = delivery.card_id
            delivery.has_card = bool(card)
            delivery.native_balance = card.points
            delivery.native_expiry = card.expiration_date

    @api.constrains("card_id", "program_id", "order_id", "currency_id")
    def _check_card(self):
        for delivery in self:
            card = delivery.card_id
            if card and (card.program_id != delivery.program_id or card.order_id != delivery.order_id
                         or card.currency_id != delivery.currency_id or card.program_type != "gift_card"):
                raise ValidationError(self.env._("Card does not match this purchase."))

    def _check_transition(self, target):
        """Graph check only. No payment, cancellation or transport authority."""
        self.ensure_one()
        if target not in TRANSITIONS.get(self.state, ()):
            raise ValidationError(self.env._("Invalid delivery state transition."))

    @api.model
    def _prepare_purchase(self, line, *, sender, recipient, email, message="", mode="immediate", day=None):
        if not self.env.su or line._name != "sale.order.line":
            raise AccessError(self.env._("Trusted purchase workflow required."))
        line = self.env["sale.order.line"].browse(line.ensure_one().id).exists()
        order = line.order_id
        site = order.website_id
        product = line.product_id.product_tmpl_id
        if (not site or not site.gt_gift_delivery_enabled or not product.gt_gift_delivery_enabled
                or order.state not in ("draft", "sent") or line.product_uom_qty != 1
                or line.is_reward_line or line.combo_item_id or line.product_uom_id != line.product_id.uom_id
                or order.company_id != site.company_id or order.company_id != self.env.company
                or any(tx.state in ("authorized", "done") for tx in order.transaction_ids)):
            raise ValidationError(self.env._("Expected one configured gift on a matching website quotation."))
        program = product._gt_gift_program(site)
        amount = order._get_order_line_price(line, "price_total")
        rule = program.rule_ids
        threshold_base = amount if rule.minimum_amount_tax_mode == "incl" else line.price_subtotal
        if (order.currency_id != program.currency_id or not math.isfinite(amount)
                or order.currency_id.compare_amounts(amount, 0) <= 0
                or not program.filtered_domain(order._get_program_domain())
                or threshold_base < rule._compute_amount(order.currency_id)):
            raise ValidationError(self.env._("Check purchase amount, currency and program validity."))
        values = personalization(sender, recipient, email, message)
        requested = site._gt_schedule_utc(mode, day, fields.Datetime.now())
        values.update(
            name=f"GV-{uuid4().hex[:12].upper()}", company_id=order.company_id.id,
            website_id=site.id, purchaser_id=order.partner_id.id, order_id=order.id,
            line_id=line.id, program_id=program.id, currency_id=order.currency_id.id,
            original_amount=amount, state="awaiting_payment", mode=mode, requested_date=day,
            timezone=site.gt_gift_timezone, local_hour=site.gt_gift_hour,
            horizon_days=site.gt_gift_horizon, requested_at=requested,
        )
        if self.search_count([("line_id", "=", line.id)]):
            raise ValidationError(self.env._("This line already has a delivery."))
        clean = self.with_context({}, allowed_company_ids=[order.company_id.id])
        delivery = super(GiftDelivery, clean).create(values)
        delivery.env["gt.gift.delivery.log"]._record_creation(delivery)
        return delivery

    def _advance(self, state, **values):
        if not self.env.su:
            raise AccessError(self.env._("Trusted workflow required."))
        previous = self.state
        self._check_transition(state)
        super().write(dict(values, state=state))
        self.env["gt.gift.delivery.log"]._record_change(self, previous)

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._("Use the internal purchase workflow."))

    def write(self, vals):
        raise AccessError(self.env._("Delivery records cannot be edited directly."))

    @api.ondelete(at_uninstall=False)
    def _prevent_deletion(self):
        raise AccessError(self.env._("Delivery records are retained for audit."))
