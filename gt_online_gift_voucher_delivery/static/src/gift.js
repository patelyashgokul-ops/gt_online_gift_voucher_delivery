import { Interaction } from "@web/public/interaction";
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";
import { _t } from "@web/core/l10n/translation";

class GiftForm extends Interaction {
    static selector = "form.gt_gift";
    dynamicContent = {
        _root: { "t-on-input": this.preview, "t-on-submit.prevent": this.submitGift },
    };
    start() {
        this.intent = crypto.randomUUID().replaceAll("-", "");
        this.preview();
    }
    preview() {
        const fields = this.el.elements;
        this.el.querySelector(".gt_feedback").hidden = true;
        const scheduled = fields.mode.value === "scheduled";
        this.el.querySelector(".gt_date").hidden = !scheduled;
        fields.day.required = scheduled;
        if (!scheduled) {
            fields.day.value = "";
        }
        for (const node of this.el.querySelectorAll("[data-preview]")) {
            const key = node.dataset.preview;
            if (key === "mode") {
                node.textContent = scheduled ? _t("Scheduled for ") : _t("After payment");
            } else {
                node.textContent = fields[key].value.trim() ||
                    ({recipient: _t("your recipient"), sender: _t("you")}[key] || "");
            }
        }
    }
    async submitGift() {
        const form = this.el;
        const button = form.querySelector("button");
        const feedback = form.querySelector(".gt_feedback");
        if (button.disabled) {
            return;
        }
        form.classList.add("was-validated");
        if (!form.checkValidity()) {
            feedback.hidden = false;
            feedback.textContent = _t("Check the highlighted fields before continuing.");
            form.querySelector(":invalid:not(fieldset)")?.focus();
            return;
        }
        feedback.hidden = true;
        button.disabled = true;
        form.setAttribute("aria-busy", "true");
        const gift = Object.fromEntries(new FormData(form));
        const {line, revision, product, template} = form.dataset;
        try {
            if (line) {
                await rpc("/shop/cart/gift/edit", {line_id: Number(line), revision: Number(revision), gift});
            } else {
                await rpc("/shop/cart/add", {product_id: Number(product), product_template_id: Number(template),
                    quantity: 1, gt_gift: gift, gt_intent: this.intent});
            }
            window.location.assign("/shop/cart");
        } catch (error) {
            feedback.hidden = false;
            feedback.textContent = error.data?.name === "odoo.exceptions.ValidationError"
                ? error.data.message : _t("Check your gift details and try again.");
            button.disabled = false;
            form.removeAttribute("aria-busy");
        }
    }
}
registry.category("public.interactions").add("gt.gift_form", GiftForm);


