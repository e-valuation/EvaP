from model_bakery import baker

from evap.merchandise.models import Item, Status


def make_statuses():
    for threshold, name, item_name in (
        (0, "Blue", None),
        (10, "Green", "Sticker"),
        (25, "Bronze", "Bag"),
        (35, "Silver", "Mug"),
        (50, "Gold", "T-shirt"),
    ):
        item = baker.make(Item, sku=f"STATUS-{threshold}", name_en=item_name, name_de=item_name) if item_name else None
        baker.make(Status, threshold=threshold, name_en=name, color1="#123456", color2="#654321", item=item)
