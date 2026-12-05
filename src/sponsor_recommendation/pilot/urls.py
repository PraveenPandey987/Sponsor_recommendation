from django.urls import path

from . import views

urlpatterns = [
    path("briefs/", views.briefs),
    path("briefs/<int:pk>/", views.detail),
    path("briefs/<int:pk>/approve/", views.approve),
    path("roster/", views.roster),
]
