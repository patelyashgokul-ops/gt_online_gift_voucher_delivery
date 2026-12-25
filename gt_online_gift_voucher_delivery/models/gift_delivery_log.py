from odoo import api, fields, models
from odoo.exceptions import AccessError

from .gift_delivery import STATES


class GiftDeliveryLog(models.Model):
    _name = "gt.gift.delivery.log"
    _description = "Gift Delivery History"
    _order = "event_at desc, id desc"
    _check_company_auto = True

    delivery_id = fields.Many2one("gt.gift.delivery", required=True, index=True,
                                  check_company=True, ondelete="restrict")
    company_id = fields.Many2one("res.company", required=True, index=True, ondelete="restrict")
    event_type = fields.Selection([("created", "Created")], required=True)
    event_at = fields.Datetime(required=True)
    actor_id = fields.Many2one("res.users", ondelete="set null")
    previous_state = fields.Selection(STATES)
    new_state = fields.Selection(STATES, required=True)
    description = fields.Char(required=True)
    attempt_ref = fields.Char()

    @api.model
    def _record_creation(self, delivery):
        if not self.env.su or delivery.state != "awaiting_payment" or delivery.log_ids:
            raise AccessError(self.env._("Trusted creation event required."))
        return super().create({
            "delivery_id": delivery.id, "company_id": delivery.company_id.id,
            "event_type": "created", "event_at": fields.Datetime.now(),
            "actor_id": self.env.uid, "new_state": delivery.state,
            "description": "Purchase recorded. Awaiting payment.",
        })

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._("History is recorded by the delivery workflow."))

    def write(self, vals):
        raise AccessError(self.env._("Delivery history is immutable."))

    @api.ondelete(at_uninstall=False)
    def _prevent_deletion(self):
        raise AccessError(self.env._("Delivery history is retained for audit."))
