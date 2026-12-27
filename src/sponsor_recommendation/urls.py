from django.contrib.auth.views import LoginView, LogoutView
from django.urls import include, path
from django.views.generic import RedirectView

from .pilot import portal, publisher_portal, reference_review, reviewer_portal
from .views import health

urlpatterns = [
    path("portal/calibration/<int:pk>/", reference_review.review, name="reference-review"),
    path("portal/publish/<int:pk>/", publisher_portal.publish, name="publish-preview"),
    path("portal/reviews/", reviewer_portal.queue, name="review-queue"),
    path("portal/reviews/<int:pk>/", reviewer_portal.card, name="review-card"),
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
