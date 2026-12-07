from django.contrib.auth.views import LoginView, LogoutView
from django.urls import include, path
from django.views.generic import RedirectView

from .pilot import portal
from .views import health

urlpatterns = [
    path("portal/briefs/<int:pk>/", portal.confirmed),
    path("", RedirectView.as_view(url="/portal/")),
    path("portal/", portal.home, name="home"),
    path("portal/new/", portal.edit, name="new-brief"),
    path("portal/briefs/<int:pk>/edit/", portal.edit, name="edit-brief"),
    path("accounts/logout/", LogoutView.as_view(next_page="/accounts/login/"), name="logout"),
    path("", include("sponsor_recommendation.pilot.run_urls")),
    path("health/", health, name="health"),
    path("api/", include("sponsor_recommendation.pilot.urls")),
    path("accounts/login/", LoginView.as_view(), name="login"),
]
