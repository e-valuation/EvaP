from django.urls import path

from evap.merchandise import views

app_name = "merchandise"

urlpatterns = [
    path("", views.index, name="index"),
    path("items/new", views.edit_item, name="add_item"),
    path("items/<int:item_id>/edit", views.edit_item, name="edit_item"),
    path("items/<int:item_id>/stock", views.stock, name="stock"),
]
