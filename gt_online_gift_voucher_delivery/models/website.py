from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.exceptions import ValidationError

MANAGERS = "gt_online_gift_voucher_delivery.group_manager,base.group_system"
READERS = "gt_online_gift_voucher_delivery.group_operator,base.group_system"


class Website(models.Model):
    _inherit = "website"

    gt_gift_delivery_enabled = fields.Boolean("Managed gift delivery", default=False, groups=MANAGERS)
    gt_gift_timezone = fields.Char("Delivery timezone", required=True, default="UTC", groups=MANAGERS)
    gt_gift_hour = fields.Integer("Local delivery hour", required=True, default=9, groups=MANAGERS)
    gt_gift_horizon = fields.Integer("Maximum days ahead", required=True, default=365, groups=MANAGERS)

    @api.constrains("gt_gift_hour", "gt_gift_horizon", "gt_gift_timezone")
    def _gt_check_schedule(self):
        for site in self:
            if site.gt_gift_timezone not in pytz.all_timezones_set:
                raise ValidationError(self.env._("Use an IANA timezone such as Europe/Paris."))
            if not 0 <= site.gt_gift_hour <= 23 or site.gt_gift_horizon < 1:
                raise ValidationError(self.env._("Use hour 0–23 and a positive scheduling horizon."))

    def _gt_schedule_utc(self, mode, day, now):
        """Return naive UTC. Reject both gaps and folds instead of shifting a gift."""
        self.ensure_one()
        self._gt_check_schedule()
        if mode == "immediate" and not day:
            return now
        if mode != "scheduled" or not day:
            raise ValidationError(self.env._("Choose immediate or a valid scheduled date."))
        if isinstance(day, str) and len(day) != 10:
            raise ValidationError(self.env._("Use a date in YYYY-MM-DD format."))
        try:
            day = fields.Date.to_date(day)
            zone = pytz.timezone(self.gt_gift_timezone)
            today = pytz.UTC.localize(now).astimezone(zone).date()
            local = zone.localize(datetime.combine(day, time(self.gt_gift_hour)), is_dst=None)
            target = local.astimezone(pytz.UTC).replace(tzinfo=None)
        except (ValueError, TypeError, OverflowError, pytz.InvalidTimeError) as exc:
            raise ValidationError(self.env._("Invalid or ambiguous local delivery time.")) from exc
        if target <= now or not 0 <= (day - today).days <= self.gt_gift_horizon:
            raise ValidationError(self.env._("Choose a future time within the website horizon."))
        return target
