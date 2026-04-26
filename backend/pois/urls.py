from django.urls import path
from . import views

urlpatterns = [
    path("near", views.near),
    path("along-route", views.along_route),
]
