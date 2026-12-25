from datetime import datetime, date

from odoo.exceptions import ValidationError

from .common import GiftCase, MODULE


class TestConfiguration(GiftCase):
    def test_02_dependencies(self):
        for name in ("website_sale_loyalty", "sale_loyalty", "website_sale", "loyalty",
                     "portal", "mail", "payment"):
            self.assertEqual(self.env.ref("base.module_" + name).state, "installed")

    def test_03_ordinary(self):
        self.line.product_id = self.ordinary.product_variant_id
        self.line.product_uom_qty = 3
        self.assertFalse(self.line.gt_gift_delivery_ids)
        self.assertEqual(self.line.product_uom_qty, 3)

    def test_04_unmanaged(self):
        self.line.product_uom_qty = 2
        self.assertFalse(self.product.gt_gift_delivery_enabled)
        self.assertFalse(self.line.gt_gift_delivery_ids)

    def test_05_configuration(self):
        self.enable()
        self.assertEqual(self.product._gt_gift_program(self.site), self.program)

    def test_06_invalid(self):
        with self.assertRaises(ValidationError):
            self.ordinary.gt_gift_delivery_enabled = True
        with self.assertRaises(ValidationError):
            self.program.ecommerce_ok = False
            self.enable()
        with self.assertRaises(ValidationError):
            self.program.rule_ids.reward_point_split = False
            self.enable()
        with self.assertRaises(ValidationError):
            self.program.rule_ids.copy({"program_id": self.program.id, "product_ids": [(6, 0, self.gift.ids)]})
            self.enable()

    def test_07_wallet(self):
        with self.assertRaises(ValidationError):
            self.env.ref("loyalty.ewallet_product_50").product_tmpl_id.gt_gift_delivery_enabled = True

    def test_12_timezone(self):
        for field, value in [("timezone", "Atlantis/Missing"), ("hour", 24), ("horizon", 0)]:
            with self.assertRaises(ValidationError):
                self.site.write({"gt_gift_" + field: value})

    def test_13_horizon(self):
        self.site.gt_gift_horizon = 1
        now = datetime(2026, 1, 1, 10)
        with self.assertRaises(ValidationError):
            self.site._gt_schedule_utc("scheduled", date(2026, 1, 3), now)
        self.assertEqual(self.site._gt_schedule_utc("scheduled", date(2026, 1, 2), now),
                         datetime(2026, 1, 2, 9))

    def test_14_dst(self):
        self.site.gt_gift_timezone = "America/New_York"
        now = datetime(2026, 1, 1)
        for hour, day in [(2, date(2026, 3, 8)), (1, date(2026, 11, 1))]:
            self.site.gt_gift_hour = hour
            with self.assertRaises(ValidationError):
                self.site._gt_schedule_utc("scheduled", day, now)
        self.assertEqual(self.site._gt_schedule_utc("scheduled", date(2026, 7, 1), now),
                         datetime(2026, 7, 1, 5))

    def test_23_views(self):
        for model, xml_id, kind in [
            ("gt.gift.delivery", MODULE + ".gift_delivery_" + k, k)
            for k in ("list", "form", "search")
        ] + [("website", "website.view_website_form", "form"),
             ("product.template", "product.product_template_form_view", "form"),
             ("gt.gift.delivery.log", MODULE + ".gift_delivery_log_list", "list")]:
            arch = self.env[model].get_view(self.env.ref(xml_id).id, kind)["arch"]
            self.assertIn("gt_gift_delivery_enabled" if kind == "form" and model != "gt.gift.delivery"
                          else "<" + kind, arch)

    def test_24_defaults(self):
        self.assertFalse(self.site.gt_gift_delivery_enabled)
        self.assertFalse(self.product.gt_gift_delivery_enabled)
        self.assertEqual((self.site.gt_gift_timezone, self.site.gt_gift_hour,
                          self.site.gt_gift_horizon), ("UTC", 9, 365))
