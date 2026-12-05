from django.contrib.auth.views import LoginView
from django.urls import include, path

from .views import health

urlpatterns = [
    path("health/", health, name="health"),
    path("api/", include("sponsor_recommendation.pilot.urls")),
    path("accounts/login/", LoginView.as_view(), name="login"),
]
