import os
import re
from datetime import timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import float_round

from .gift_delivery import personalization
from .website import READERS


def development(env):
    db = env.cr.dbname
    return bool(re.fullmatch(r"gt171_p2_[0-9]+", db) and os.getenv("GT_GIFT_TEST_DB") == db)


def clean_gift(data, site):
    if not isinstance(data, dict) or set(data) != {"sender", "recipient", "email", "message", "mode", "day"}:
        raise ValidationError(site.env._("Complete the gift details."))
    if not all(isinstance(v, str) for v in data.values()):
        raise ValidationError(site.env._("Invalid gift details."))
    values = personalization(data["sender"], data["recipient"], data["email"], data["message"])
    site._gt_schedule_utc(data["mode"], data["day"] or None, fields.Datetime.now())
    return dict(sender=values["sender_name"], recipient=values["recipient_name"],
                email=values["recipient_email"], message=values["message"],
                mode=data["mode"], day=data["day"])


class Product(models.Model):
    _inherit = "product.template"

    def _gt_offer(self, website):
        product, site = self.sudo(), website.sudo()
        if not product.gt_gift_delivery_enabled:
            return None
        if not (development(self.env) and site.gt_gift_delivery_enabled and product.is_published
                and product.product_variant_id.active and not product.attribute_line_ids
                and not product.product_variant_id._has_multiple_uoms()
                and "pos.order" not in self.env.registry):
            return False
        try:
            program = product._gt_gift_program(site)
            today = fields.Date.today()
            if (program.limit_usage or program.date_from and today < program.date_from
                    or program.date_to and today > program.date_to
                    or program.pricelist_ids and site.pricelist_id not in program.pricelist_ids
                    or program.currency_id.decimal_places > 2):
                return False
            site._gt_check_schedule()
        except ValidationError:
            return False
        now = pytz.UTC.localize(fields.Datetime.now()).astimezone(pytz.timezone(site.gt_gift_timezone))
        return dict(zone=site.gt_gift_timezone, hour="%02d:00" % site.gt_gift_hour,
                    first=(now.date() + timedelta(days=int(now.hour >= site.gt_gift_hour))).isoformat(),
                    last=(now.date() + timedelta(days=site.gt_gift_horizon)).isoformat(),
                    program=program)


class CartLine(models.Model):
    _inherit = "sale.order.line"

    gt_details = fields.Json(copy=False, groups="base.group_system")
    gt_intent = fields.Char(copy=False, groups="base.group_system")
    gt_revision = fields.Integer(copy=False, groups="base.group_system")
    _intent_unique = models.Constraint("UNIQUE(order_id, gt_intent)", "Gift already added.")

    def _gt_summary(self):
        line = self.sudo()
        data = line.gt_details
        if not data:
            return False
        return dict(recipient=data["recipient"], sender=data["sender"], day=data["day"],
                    email=data["email"][:1] + "•••@" + data["email"].rsplit("@", 1)[1],
                    revision=line.gt_revision)

    def _gt_check_value(self):
        self.ensure_one()
        order = self.order_id
        site = order.website_id
        product = self.product_id
        offer = product.product_tmpl_id._gt_offer(site) if site else False
        if not (offer and self.gt_details and self.product_uom_qty == 1
                and product == product.product_tmpl_id.product_variant_id
                and not (self.discount or self.is_reward_line or self.combo_item_id or self.linked_line_id)
                and self.product_uom_id == product.uom_id and order.company_id == site.company_id
                and order.currency_id == offer["program"].currency_id and order.pricelist_id.active
                and order.pricelist_id.currency_id == order.currency_id
                and offer["program"].filtered_domain(order._get_program_domain())):
            raise ValidationError(self.env._("Check the gift product, website, quantity and currency."))
        expected = self.new({"order_id": order.id, "product_id": product.id,
                             "product_uom_id": product.uom_id.id, "product_uom_qty": 1})
        expected._reset_price_unit()
        amount = order._get_order_line_price(self, "price_total")
        if (order.currency_id.compare_amounts(self.price_unit, expected.price_unit)
                or order.currency_id.compare_amounts(self.price_unit, product.lst_price)
                or self.tax_ids != expected.tax_ids or amount <= 0
                or order.currency_id.compare_amounts(amount, product.lst_price)
                or float_round(amount, precision_digits=2, rounding_method="DOWN") != amount):
            raise ValidationError(self.env._("Use the configured denomination without price adjustments."))
        return offer["program"]

    @api.model_create_multi
    def create(self, vals_list):
        if any(set(v) & {"gt_details", "gt_revision", "gt_intent"} for v in vals_list):
            raise ValidationError(self.env._("Use the gift form."))
        lines = super().create(vals_list)
        for line in lines.sudo():
            if line.gt_details or line.gt_intent or line.order_id.gt_snapshot:
                raise ValidationError(self.env._("This order cannot accept new lines."))
        return lines

    def write(self, vals):
        if set(vals) & {"gt_details", "gt_revision", "gt_intent"}:
            raise ValidationError(self.env._("Use the gift form."))
        identity = {"order_id", "product_id", "product_uom_id", "product_uom_qty",
                    "coupon_id", "reward_id", "points_cost"}
        if set(vals) & (identity | {"price_unit", "discount", "tax_ids"}):
            lines = self.sudo()
            managed = lines.filtered("gt_details")
            if any(lines.order_id.mapped("gt_snapshot")) or managed and set(vals) & identity:
                raise ValidationError(self.env._("Add another gift to purchase a voucher for another recipient."))
            if managed:
                # Native address changes recompute taxes and prices, even for tax-free gifts.
                with self.env.cr.savepoint():
                    result = super().write(vals)
                    for line in managed:
                        line._gt_check_value()
                    return result
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _gt_check_removal(self):
        if any(self.sudo().order_id.mapped("gt_snapshot")):
            raise ValidationError(self.env._("Payment has already started."))

    def _gt_set_details(self, gift, intent):
        self.ensure_one()
        data = clean_gift(gift, self.order_id.website_id)
        super().write(dict(gt_details=data, gt_intent=intent, gt_revision=self.gt_revision + 1))
        program = self._gt_check_value()
        self._gt_check_schedule(program)

    def _gt_check_schedule(self, program):
        site = self.order_id.website_id
        data = clean_gift(self.gt_details, site)
        due = site._gt_schedule_utc(data["mode"], data["day"] or None, fields.Datetime.now())
        if program.date_to and max(due.date(), fields.Date.to_date(data["day"]) or due.date()) > program.date_to:
            raise ValidationError(self.env._("Choose a delivery date within the gift program period."))


class Order(models.Model):
    _inherit = "sale.order"

    gt_snapshot = fields.Json(copy=False, groups="base.group_system")
    gt_intents = fields.Json(copy=False, groups="base.group_system")
    gt_deliveries = fields.One2many("gt.gift.delivery", "order_id", groups=READERS, copy=False)
    gt_count = fields.Integer(compute="_gt_count", groups=READERS)

    @api.depends("gt_deliveries")
    def _gt_count(self):
        for order in self:
            order.gt_count = len(order.gt_deliveries)

    def _gt_lines(self):
        return self.sudo().order_line.filtered(
            lambda l: l.gt_details or l.product_id.product_tmpl_id.gt_gift_delivery_enabled
        )

    def _gt_lock(self):
        self.ensure_one()
        # A write conflict under repeatable read forces concurrent requests to retry.
        self.env.cr.execute("UPDATE sale_order SET write_date = NOW() AT TIME ZONE 'UTC' WHERE id=%s", [self.id])
        self.invalidate_recordset()

    def _gt_editable(self):
        self._gt_lock()
        if self.state != "draft" or self.gt_snapshot or self.transaction_ids:
            raise ValidationError(self.env._("Start a new cart to change a purchase after payment begins."))

    def _gt_edit(self, line_id, revision, gift):
        self._gt_editable()
        line = self.order_line.filtered(lambda l: l.id == line_id)
        if not line or not line.gt_details or line.gt_revision != revision:
            raise ValidationError(self.env._("Refresh your cart before editing this gift."))
        line._gt_set_details(gift, line.gt_intent)

    def _cart_update_line_quantity(self, line_id, quantity, **kwargs):
        line = self.sudo().order_line.filtered(lambda l: l.id == line_id)
        if line.gt_details:
            self.sudo()._gt_editable()
            if quantity not in (0, 1):
                raise ValidationError(self.env._("Add another gift to purchase a voucher for another recipient."))
        return super()._cart_update_line_quantity(line_id, quantity, **kwargs)

    def _cart_find_product_line(self, product_id, uom_id, *args, **kwargs):
        if self.env["product.product"].sudo().browse(product_id).product_tmpl_id.gt_gift_delivery_enabled:
            return self.env["sale.order.line"]
        return super()._cart_find_product_line(product_id, uom_id, *args, **kwargs).filtered(
            lambda line: not line.sudo().gt_details)

    def _cart_add(self, product_id, quantity=1.0, *, uom_id=None, **kwargs):
        product = self.env["product.product"].sudo().browse(product_id)
        if not product.product_tmpl_id.gt_gift_delivery_enabled:
            return super()._cart_add(product_id, quantity, uom_id=uom_id, **kwargs)
        order = self.sudo()
        order._gt_editable()
        intent = kwargs.pop("gt_intent", None)
        data = clean_gift(kwargs.pop("gt_gift", None), order.website_id)
        if (quantity != 1 or uom_id and uom_id != product.uom_id.id
                or not isinstance(intent, str) or not re.fullmatch("[a-f0-9]{32}", intent)
                or any(v for v in kwargs.values()) or not product.product_tmpl_id._gt_offer(order.website_id)):
            raise ValidationError(self.env._("Choose one eligible gift and complete its details."))
        if intent in (order.gt_intents or []):
            line = order.order_line.filtered(lambda l: l.gt_intent == intent)
            if line and line.product_id == product and line.gt_details == data:
                return dict(line_id=line.id, added_qty=0, quantity=1, warning="", tracking_info=[])
            raise ValidationError(self.env._("This gift request has expired. Refresh the page."))
        result = super()._cart_add(product_id, quantity, uom_id=uom_id, **kwargs)
        line = order.order_line.filtered(lambda l: l.id == result["line_id"])
        line._gt_set_details(data, intent)
        super(Order, order).write({"gt_intents": [*(order.gt_intents or []), intent]})
        return result

    def _program_check_compute_points(self, programs):
        result = super()._program_check_compute_points(programs)
        lines = self._gt_lines()
        if lines:
            gifts = programs.filtered(lambda p: p.program_type in ("gift_card", "ewallet"))
            for rule, products in gifts._get_valid_products(lines.product_id).items():
                if products:
                    result[rule.program_id] = {"error": self.env._("Managed gifts are issued after payment.")}
        return result

    def _gt_validate(self, frozen=False):
        lines = self._gt_lines()
        programs = self.env["loyalty.program"]
        if (self.currency_id.compare_amounts(self.amount_total, 0) <= 0
                or self.order_line.filtered(lambda l: l.coupon_id.program_type in ("gift_card", "ewallet"))):
            raise ValidationError(self.env._("Pay for gifts using a supported online payment method."))
        for line in lines:
            program = line._gt_check_value()
            programs |= program
            if not frozen:
                line._gt_check_schedule(program)
        if (programs.trigger_product_ids & (self.order_line - lines).product_id
                or programs & self.coupon_point_ids.coupon_id.program_id):
            raise ValidationError(self.env._("Buy unmanaged cards from this program separately."))
        return lines

    def write(self, vals):
        if {"gt_snapshot", "gt_intents"} & vals.keys():
            raise ValidationError(self.env._("Gift checkout data is protected."))
        if set(vals) & {"partner_id", "partner_invoice_id", "partner_shipping_id", "website_id",
                        "company_id", "pricelist_id", "currency_id", "fiscal_position_id"}:
            if any(self.sudo().mapped("gt_snapshot")):
                raise ValidationError(self.env._("This purchase is frozen."))
        return super().write(vals)

    def action_confirm(self):
        for order in self.sudo():
            if order._gt_lines():
                order._gt_validate(frozen=bool(order.gt_snapshot))
                if not order.gt_snapshot:
                    raise ValidationError(self.env._("Start website payment before confirming managed gifts."))
        return super().action_confirm()

    def _gt_freeze(self):
        self._gt_lock()
        if self.gt_snapshot:
            self._gt_recheck()
            return
        if self.state not in ("draft", "sent") or self.partner_id.is_public or self.gt_deliveries:
            raise ValidationError(self.env._("Complete checkout before starting payment."))
        for line in self._gt_validate():
            self.env["gt.gift.delivery"]._prepare_purchase(line, **line.gt_details)
        super().write({"gt_snapshot": self._gt_terms()})

    def _gt_terms(self):
        return [self.company_id.id, self.website_id.id, self.partner_id.id, self.partner_invoice_id.id,
                self.partner_shipping_id.id, self.pricelist_id.id, self.currency_id.id, self.amount_total,
                [[l.id, l.product_id.id, l.product_uom_qty, l.product_uom_id.id, l.price_unit,
                  l.discount, sorted(l.tax_ids.ids), l.price_total, l.gt_revision]
                 for l in self.order_line.sorted("id")]]

    def _gt_recheck(self):
        if not self.gt_snapshot or self._gt_terms() != self.gt_snapshot:
            raise ValidationError(self.env._("The paid order no longer matches checkout."))
        lines = self._gt_validate(frozen=True)
        if not lines or set(lines.ids) != set(self.gt_deliveries.line_id.ids):
            raise ValidationError(self.env._("The gift purchase could not be matched."))
