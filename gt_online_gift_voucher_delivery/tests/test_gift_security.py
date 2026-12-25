from odoo.exceptions import AccessError, ValidationError

from .common import GiftCase


class TestSecurity(GiftCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.setup_security()
        cls.enable()
        cls.record = cls.purchase()

    def test_17_company(self):
        with self.assertRaises(ValidationError):
            self.product._gt_gift_program(self.other_site)
        for record in (self.record, self.record.log_ids):
            restricted = record.with_user(self.operator).with_context(allowed_company_ids=[self.other.id])
            self.assertFalse(restricted.search([("id", "=", record.id)]))
            with self.assertRaises(AccessError):
                restricted.read(["company_id"])
            self.assertTrue(restricted.with_context(allowed_company_ids=[self.company.id]).read(["company_id"]))

    def check_denied(self, user):
        for record in (self.record, self.record.log_ids):
            target = record.with_user(user)
            with self.assertRaises(AccessError):
                target.read(["company_id"])
            with self.assertRaises(AccessError):
                target.search([])
            with self.assertRaises(AccessError):
                target.create({})
            with self.assertRaises(AccessError):
                target.unlink()

    def test_18_internal(self):
        self.check_denied(self.internal)
        with self.assertRaises(AccessError):
            self.site.with_user(self.internal).write({"gt_gift_hour": 13})

    def test_19_state(self):
        for user in (self.operator, self.manager):
            record = self.record.with_user(user).with_context(trusted=True, bypass=True)
            self.assertEqual(record.read(["state"])[0]["state"], "awaiting_payment")
            with self.assertRaises(AccessError):
                record.write({"state": "sent"})
            with self.assertRaises(AccessError):
                record.write({"original_amount": 1000})
            with self.assertRaises(AccessError):
                record.unlink()
            with self.assertRaises(AccessError):
                record._prepare_purchase(self.line, sender="A", recipient="B", email="a@b.org")
            with self.assertRaises(AccessError):
                record.read(["card_id"])
        with self.assertRaises(ValidationError):
            self.record._check_transition("sent")
        self.record._check_transition("scheduled")
        with self.assertRaises(AccessError):
            self.record.write({"state": "scheduled"})

    def test_20_history(self):
        for user in (self.operator, self.manager):
            log = self.record.log_ids.with_user(user)
            self.assertEqual(log.read(["event_type"])[0]["event_type"], "created")
            with self.assertRaises(AccessError):
                log.create({})
            with self.assertRaises(AccessError):
                log.write({"description": "Forged"})
            with self.assertRaises(AccessError):
                log.unlink()

    def test_21_public_portal(self):
        for user in (self.env.ref("base.public_user"), self.portal):
            self.check_denied(user)

    def test_reader_form_data(self):
        record = self.record.with_user(self.operator)
        fields = ["order_id", "line_id", "purchaser_id", "program_id", "website_id",
                  "native_balance", "native_expiry", "has_card", "log_ids", "recipient_email"]
        result = record.read(fields)[0]
        self.assertFalse(result["has_card"])
        self.assertEqual(result["log_ids"], self.record.log_ids.ids)
        self.assertEqual(result["recipient_email"], self.record.recipient_email)

    def test_manager_native_permissions(self):
        with self.assertRaises(AccessError):
            self.site.with_user(self.manager).write({"gt_gift_hour": 12})
        self.manager.write({"group_ids": [(4, self.env.ref("website.group_website_designer").id)]})
        self.site.with_user(self.manager).write({"gt_gift_hour": 12})
        self.assertEqual(self.site.gt_gift_hour, 12)
        self.operator.write({"group_ids": [(4, self.env.ref("website.group_website_designer").id)]})
        with self.assertRaises(AccessError):
            self.site.with_user(self.operator).write({"gt_gift_hour": 14})
