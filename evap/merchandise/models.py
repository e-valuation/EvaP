import uuid

from django.core.validators import RegexValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from evap.evaluation.models import UserProfile
from evap.evaluation.tools import translate


class Item(models.Model):
    # SKU = stock keeping unit; identifies an item across translations and systems
    sku = models.CharField(_("SKU"), max_length=64, unique=True)
    name_de = models.CharField(_("Name (German)"), max_length=128)
    name_en = models.CharField(_("Name (English)"), max_length=128)
    name = translate(en="name_en", de="name_de")

    def __str__(self):
        return f"{self.name} ({self.sku})"


validate_color = RegexValidator(r"^#[0-9a-fA-F]{6}\Z", _("Enter a color in #RRGGBB format."))


class Status(models.Model):
    threshold = models.PositiveIntegerField(_("Status points"), unique=True)
    name_de = models.CharField(_("Name (German)"), max_length=128)
    name_en = models.CharField(_("Name (English)"), max_length=128)
    name = translate(en="name_en", de="name_de")
    color1 = models.CharField(_("First gradient color"), max_length=7, validators=[validate_color])
    color2 = models.CharField(_("Second gradient color"), max_length=7, validators=[validate_color])
    item = models.ForeignKey(Item, models.PROTECT, blank=True, null=True, verbose_name=_("Item"))

    class Meta:
        ordering = ["threshold"]

    def __str__(self):
        return self.name

    @property
    def can_delete(self) -> bool:
        return self.threshold != 0 and not self.entitlement_set.exists()


class HandoutCode(models.Model):
    user = models.OneToOneField(UserProfile, models.CASCADE)
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)


class Entitlement(models.Model):
    # Keep entitlements and handout history for stock counts and statistics after account deletion.
    user = models.ForeignKey(UserProfile, models.SET_NULL, null=True)
    status = models.ForeignKey(Status, models.PROTECT)
    # Subsequent status edits must not change the earned item or the threshold in handout reports.
    threshold_at_granting = models.PositiveIntegerField()
    item = models.ForeignKey(Item, models.PROTECT)
    earned_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "status"], name="one_entitlement_per_status"),
        ]


class Handout(models.Model):
    entitlement = models.OneToOneField(Entitlement, models.PROTECT)
    handed_out_at = models.DateTimeField(auto_now_add=True, db_index=True)
    handed_out_by = models.ForeignKey(UserProfile, models.SET_NULL, null=True)


class StockAdjustment(models.Model):
    item = models.ForeignKey(Item, models.PROTECT, related_name="adjustments")
    delta = models.IntegerField()
    recorded_at = models.DateTimeField(auto_now_add=True)
    recorded_by = models.ForeignKey(UserProfile, models.SET_NULL, null=True)
    reason = models.CharField(max_length=256)


# Register signal handlers after the models they use are defined
from evap.merchandise import tools  # noqa: E402, F401  # pylint: disable=unused-import
