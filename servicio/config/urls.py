from django.contrib import admin
from django.urls import path

from indicadores import views

urlpatterns = [
    path("salud/", views.salud, name="salud"),
    path("v1/indicadores/<str:codigo>/", views.en_fecha, name="en_fecha"),
    path("v1/indicadores/<str:codigo>/serie/", views.serie, name="serie"),
    path("v1/convertir/", views.convertir, name="convertir"),
    path("admin/", admin.site.urls),
]
