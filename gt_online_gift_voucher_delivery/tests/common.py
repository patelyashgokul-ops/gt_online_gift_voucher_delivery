from odoo.tests.common import TransactionCase, new_test_user

MODULE = "gt_online_gift_voucher_delivery"


class GiftCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.site = cls.env["website"].search([("company_id", "=", cls.company.id)], limit=1)
        cls.gift = cls.env.ref("loyalty.gift_card_product_50")
        cls.product = cls.gift.product_tmpl_id
        cls.program = cls.env.ref("loyalty.gift_card_program")
        cls.ordinary = cls.env["product.template"].create({"name": "Ordinary", "type": "service"})
        cls.delivery = cls.env["gt.gift.delivery"].sudo()
        cls.order = cls.env["sale.order"].create({
            "partner_id": cls.env.ref("base.user_admin").partner_id.id, "website_id": cls.site.id,
        })
        cls.line = cls.new_line()

    @classmethod
    def new_line(cls):
        return cls.env["sale.order.line"].create({
            "order_id": cls.order.id, "product_id": cls.gift.id,
            "product_uom_qty": 1, "price_unit": 50,
        })

    @classmethod
    def enable(cls):
        cls.site.gt_gift_delivery_enabled = True
        cls.product.gt_gift_delivery_enabled = True

    @classmethod
    def purchase(cls, line=None, **values):
        data = dict(sender="Taylor", recipient="Robin", email="robin+gift@example.org",
                    message="Private <b>gift</b>")
        return cls.delivery._prepare_purchase(line or cls.line, **{**data, **values})

    @classmethod
    def setup_security(cls):
        cls.other = cls.env["res.company"].create({"name": "Gift Company B"})
        cls.other_site = cls.env["website"].create({"name": "Gift B", "company_id": cls.other.id})
        cls.operator = new_test_user(cls.env, login="gift_operator", groups=MODULE + ".group_operator",
                                     company_ids=[(6, 0, [cls.company.id, cls.other.id])])
        cls.manager = new_test_user(cls.env, login="gift_manager", groups=MODULE + ".group_manager")
        cls.internal = new_test_user(cls.env, login="gift_internal")
        cls.portal = new_test_user(cls.env, login="gift_portal", groups="base.group_portal")
