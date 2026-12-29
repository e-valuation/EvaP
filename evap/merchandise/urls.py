from django.urls import path

from evap.merchandise import views

app_name = "merchandise"

urlpatterns = [
    path("", views.index, name="index"),
    path("items/new", views.edit_item, name="add_item"),
    path("items/<int:item_id>/edit", views.edit_item, name="edit_item"),
    path("items/<int:item_id>/stock", views.stock, name="stock"),
    path("statuses/new", views.edit_status, name="add_status"),
    path("statuses/<int:status_id>/edit", views.edit_status, name="edit_status"),
    path("statuses/<int:status_id>/delete", views.delete_status, name="delete_status"),
    path("handouts/", views.handout_log, name="handout_log"),
    path("code.png", views.code, name="code"),
    path("scan/", views.scan, name="scan"),
    path("handout/<uuid:token>/", views.handout, name="handout"),
    path("handout/user/<int:user_id>/", views.handout, name="user_handout"),
]
