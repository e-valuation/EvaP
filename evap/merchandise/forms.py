from django import forms
from django.utils.translation import gettext_lazy as _

from evap.evaluation.models import UserProfile
from evap.merchandise.models import HandoutCode, Item, Status, StockAdjustment, validate_color


class ItemForm(forms.ModelForm):
    class Meta:
        model = Item
        fields = ("sku", "name_en", "name_de")


class ColorInput(forms.ColorInput):
    # Color inputs always have a value and do not support required or maxlength.
    def use_required_attribute(self, initial):
        return False

    def format_value(self, value):
        return value if value and validate_color.regex.fullmatch(value) else None


class StatusForm(forms.ModelForm):
    class Meta:
        model = Status
        fields = ("threshold", "name_en", "name_de", "color1", "color2", "item")
        widgets = {
            "color1": ColorInput,
            "color2": ColorInput,
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("color1", "color2"):
            self.fields[name].widget.attrs.pop("maxlength")
        if self.instance.threshold == 0:
            # Everyone starts here before earning any points.
            self.fields["threshold"].disabled = True
            self.fields["item"].disabled = True

    def clean(self):
        data = super().clean()
        if data.get("threshold") == 0 and data.get("item"):
            self.add_error("item", _("The initial status cannot have an item."))
        return data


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


class HandoutLogForm(forms.Form):
    start_date = forms.DateField(label=_("From"), required=False, localize=True)
    end_date = forms.DateField(label=_("Through"), required=False, localize=True)
    item = forms.ModelMultipleChoiceField(label=_("Items"), required=False, queryset=Item.objects.order_by("sku"))
    actor = forms.ModelMultipleChoiceField(
        label=_("Handed out by"), required=False, queryset=UserProfile.objects.filter(handout__isnull=False).distinct()
    )

    def clean(self):
        data = super().clean()
        if data.get("start_date") and data.get("end_date") and data["end_date"] < data["start_date"]:
            self.add_error("end_date", _("End date must be on or after the start date."))
        return data

    def filter_handouts(self, handouts):
        if not self.is_valid():
            return handouts.none()
        for field, lookup in (
            ("start_date", "handed_out_at__date__gte"),
            ("end_date", "handed_out_at__date__lte"),
            ("item", "entitlement__item__in"),
            ("actor", "handed_out_by__in"),
        ):
            if value := self.cleaned_data[field]:
                handouts = handouts.filter(**{lookup: value})
        return handouts
