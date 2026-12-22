from django import forms
from django.utils.translation import gettext_lazy as _

from evap.merchandise.models import HandoutCode, Item, StockAdjustment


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


class HandoutCodeForm(forms.Form):
    unknown_code = _("Unknown handout ID. Please scan the QR code again.")
    code = forms.UUIDField(
        label=_("Handout ID"),
        error_messages={"required": unknown_code, "invalid": unknown_code},
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "id": "handout-id",
                "autofocus": True,
                "autocomplete": "off",
                "autocapitalize": "off",
                "spellcheck": "false",
                "aria-describedby": "scan-help",
            }
        ),
    )

    def clean_code(self):
        token = self.cleaned_data["code"]
        if (
            str(token) != self["code"].data.strip().lower()
            or not HandoutCode.objects.filter(token=token, user__is_active=True).exists()
        ):
            raise forms.ValidationError(self.unknown_code)
        return token


class HandoutForm(forms.Form):
    entitlement = forms.TypedMultipleChoiceField(
        coerce=int,
        widget=forms.CheckboxSelectMultiple,
        error_messages={
            "required": _("Select at least one entitlement."),
            "invalid_choice": _("Select outstanding entitlements for this recipient."),
        },
    )

    def __init__(self, *args, available, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["entitlement"].choices = [
            (entitlement.pk, entitlement.item.name) for entitlement, stock in available if stock > 0
        ]
