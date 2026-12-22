from django import forms
from django.utils.translation import gettext_lazy as _

from evap.merchandise.models import Item, StockAdjustment


class ItemForm(forms.ModelForm):
    class Meta:
        model = Item
        fields = ("sku", "name_en", "name_de")


class AdjustmentForm(forms.ModelForm):
    class Meta:
        model = StockAdjustment
        fields = ("delta", "reason")
        labels = {
            "delta": _("Stock change"),
            "reason": _("Reason"),
        }
        help_texts = {
            "delta": _("Enter a positive quantity for deliveries or a negative quantity for losses."),
        }
