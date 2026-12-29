from collections.abc import Iterable

from django.utils.translation import gettext as _

from evap.evaluation.tools import ExcelExporter
from evap.merchandise.models import Handout


class HandoutExporter(ExcelExporter):
    default_sheet_name = _("Handouts")

    def export_impl(self, handouts: Iterable[Handout]) -> None:  # pylint: disable=arguments-differ
        self.write_row(
            [
                _("Handout ID"),
                _("Handed out at"),
                _("Item name"),
                _("SKU"),
                _("Status points"),
                _("Earned"),
                _("Recipient"),
                _("Handed out by"),
            ],
            "bold",
        )

        for record in handouts:
            entitlement = record.entitlement
            self.write_row(
                [
                    record.pk,
                    record.handed_out_at.isoformat(),
                    entitlement.item.name,
                    entitlement.item.sku,
                    entitlement.threshold_at_granting,
                    entitlement.earned_at.isoformat(),
                    entitlement.user.email if entitlement.user else None,
                    record.handed_out_by.email if record.handed_out_by else None,
                ]
            )
