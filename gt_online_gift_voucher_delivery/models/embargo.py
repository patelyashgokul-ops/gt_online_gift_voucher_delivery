from odoo import api, fields, models
from odoo.exceptions import AccessError

_AWARD = object()
_CANCEL = object()


class Card(models.Model):
    _inherit = "loyalty.card"

    gt_held = fields.Boolean(copy=False, readonly=True, default=False)

    @api.model
    def _access_domain(self, operation):
        domain = super()._access_domain(operation)
        if operation == "read" and not self.env.su:
            return domain & fields.Domain("gt_held", "!=", True)
        return domain

    def _gt_available(self):
        if any(self.sudo().mapped("gt_held")):
            raise AccessError(self.env._("This gift is unavailable."))

    def write(self, vals):
        self._gt_available()
        if "gt_held" in vals:
            raise AccessError(self.env._("Gift status is managed by the delivery workflow."))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        cards = super().create(vals_list)
        if self.env.context.get("_gt_award") is not _AWARD:
            cards._gt_available()
        return cards

    def _send_creation_communication(self, force_send=False):
        return super(Card, self.filtered(lambda c: not c.gt_held))._send_creation_communication(force_send)

    def _send_points_reach_communication(self, points_changes):
        available = self.filtered(lambda c: not c.gt_held)
        return super(Card, available)._send_points_reach_communication(
            {card: changes for card, changes in points_changes.items() if card in available})

    def action_coupon_send(self):
        self._gt_available()
        return super().action_coupon_send()

    def action_coupon_share(self):
        self._gt_available()
        return super().action_coupon_share()

    def _get_default_template(self):
        self._gt_available()
        return super()._get_default_template()


class History(models.Model):
    _inherit = "loyalty.history"

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if self.env.context.get("_gt_award") is not _AWARD:
            records.card_id._gt_available()
        return records

    def write(self, vals):
        self.card_id._gt_available()
        if vals.get("card_id"):
            self.env["loyalty.card"].browse(vals["card_id"])._gt_available()
        return super().write(vals)

    def unlink(self):
        if self.env.context.get("_gt_cancel") is _CANCEL:
            ordinary = self.filtered(lambda h: not h.card_id.sudo().gt_held)
            return super(History, ordinary).unlink() if ordinary else True
        self.card_id._gt_available()
        return super().unlink()


class Sale(models.Model):
    _inherit = "sale.order"

    def _get_loyalty_data(self):
        data = super()._get_loyalty_data()
        if not data or not self.sudo().gt_snapshot:
            return data
        # The native portal totals all order history, including anonymous gift awards.
        held = self.env["loyalty.history"].sudo().search([
            ("order_id", "=", self.id), ("order_model", "=", self._name),
            ("card_id.gt_held", "=", True),
        ])
        if held:
            data["issued"] -= sum(held.mapped("issued"))
            if not data["cost"] and self.currency_id.is_zero(data["issued"]):
                return False
        return data

    def _apply_program_reward(self, reward, coupon, **kwargs):
        coupon._gt_available()
        return super()._apply_program_reward(reward, coupon, **kwargs)

    def _get_real_points_for_coupon(self, coupon, post_confirm=False):
        if coupon.sudo().gt_held:
            return 0
        return super()._get_real_points_for_coupon(coupon, post_confirm=post_confirm)


class Template(models.Model):
    _inherit = "mail.template"

    @api.model
    def _render_template(self, template_src, model, res_ids, *args, **kwargs):
        if model == "loyalty.card":
            self.env[model].browse(res_ids)._gt_available()
        return super()._render_template(template_src, model, res_ids, *args, **kwargs)


class Report(models.Model):
    _inherit = "ir.actions.report"

    def _get_rendering_context(self, report, docids, data):
        if report.model == "loyalty.card":
            self.env[report.model].browse(docids)._gt_available()
        return super()._get_rendering_context(report, docids, data)
