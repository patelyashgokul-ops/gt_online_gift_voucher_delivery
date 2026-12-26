from odoo.exceptions import ValidationError
from odoo.http import request, route
from odoo.addons.website_sale.controllers.cart import Cart


class GiftCart(Cart):
    def _gt_cart(self):
        cart = request.cart
        if cart and (cart.website_id != self.env.website or cart.company_id != self.env.website.company_id):
            raise ValidationError(self.env._("Refresh your cart."))
        return cart

    @route()
    def add_to_cart(self, product_template_id, product_id, quantity, **kwargs):
        product = self.env["product.product"].browse(product_id).exists()
        if product and (product.sudo().product_tmpl_id.gt_gift_delivery_enabled or "gt_gift" in kwargs):
            self._gt_cart()
            if (quantity != 1 or product.product_tmpl_id.id != product_template_id
                    or set(kwargs) != {"gt_gift", "gt_intent"}
                    or not product.product_tmpl_id._gt_offer(self.env.website)):
                raise ValidationError(self.env._("Choose one eligible gift from its product page."))
        return super().add_to_cart(product_template_id, product_id, quantity, **kwargs)

    @route("/shop/cart/gift/edit", type="jsonrpc", auth="public", website=True, methods=["POST"])
    def edit_gift(self, line_id, revision, gift):
        cart = self._gt_cart()
        if not cart or type(line_id) is not int or type(revision) is not int:
            raise ValidationError(self.env._("Refresh your cart."))
        cart._gt_edit(line_id, revision, gift)
        return True
