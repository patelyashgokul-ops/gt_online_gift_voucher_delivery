from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .website import READERS


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    # The inverse SQL constraint limits this relation to one immutable snapshot.
    gt_gift_delivery_ids = fields.One2many(
        "gt.gift.delivery", "line_id", readonly=True, copy=False, groups=READERS,
    )

    @api.constrains("product_uom_qty", "order_id", "product_id", "product_uom_id")
    def _gt_check_purchase_line(self):
        for line in self.sudo():
            delivery = line.gt_gift_delivery_ids
            if delivery and (
                line.product_uom_qty != 1 or line.order_id != delivery.order_id
                or line.product_id not in delivery.program_id.trigger_product_ids
                or line.product_uom_id != line.product_id.uom_id
            ):
                raise ValidationError(self.env._("Keep one matching product per gift delivery."))
