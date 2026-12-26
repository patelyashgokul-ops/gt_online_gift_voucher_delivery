from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .website import MANAGERS


class ProductTemplate(models.Model):
    _inherit = "product.template"

    gt_gift_delivery_enabled = fields.Boolean(
        "Managed gift delivery", default=False, copy=False, groups=MANAGERS,
        help="Reserve this denomination for managed delivery. Requires isolated test checkout.",
    )

    @api.constrains("gt_gift_delivery_enabled", "type", "sale_ok", "active", "company_id",
                    "website_id", "list_price")
    def _gt_check_opt_in(self):
        # Product editors need not have access to configuration or loyalty records.
        for product in self.sudo().filtered("gt_gift_delivery_enabled"):
            product._gt_gift_program()

    def _gt_gift_program(self, site=None):
        self.ensure_one()
        error = self.env._("Use one active service product linked to a single compatible "
                           "eCommerce Gift Card program with split monetary points.")
        variants = self.product_variant_ids
        if not (self.active and self.sale_ok and self.type == "service"
                and self.list_price > 0 and len(variants) == 1):
            raise ValidationError(error)
        programs = self.env["loyalty.program"].search([
            ("program_type", "in", ["gift_card", "ewallet"]), ("active", "=", True),
        ])
        rules = [rule for rule, products in programs._get_valid_products(variants).items()
                 if products and rule.active and rule.program_id.trigger_product_ids]
        if len(rules) != 1:
            raise ValidationError(error)
        rule = rules[0]
        program = rule.program_id
        reward = program.reward_ids
        if not (program.program_type == "gift_card" and program.ecommerce_ok
                and program.trigger == "auto" and program.applies_on == "future"
                and len(program.rule_ids) == 1 and rule.mode == "auto"
                and variants in rule.product_ids and rule.reward_point_split
                and rule.reward_point_mode == "money" and rule.reward_point_amount == 1
                and rule.minimum_qty <= 1 and len(reward) == 1
                and reward.reward_type == "discount" and reward.discount_mode == "per_point"
                and reward.discount == 1 and reward.required_points == 1
                and reward.discount_applicability == "order" and not reward.discount_max_amount):
            raise ValidationError(error)
        website = site or self.website_id or program.website_id
        company = (website and website.company_id) or self.company_id or program.company_id or self.env.company
        if (any(c and c != company for c in (self.company_id, program.company_id))
                or any(w and w != website for w in (self.website_id, program.website_id))
                or program.currency_id != company.currency_id
                or (website and website.currency_id != program.currency_id)):
            raise ValidationError(self.env._("Check Gift Card company, website and currency."))
        return program
