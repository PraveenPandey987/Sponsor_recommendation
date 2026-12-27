from django.conf import settings
from django.contrib.auth.views import LoginView, PasswordResetDoneView
from django.urls import include, path
from django.views.generic import RedirectView

from .pilot import accounts, portal, publisher_portal, reference_review, reviewer_portal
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
    path(
        "accounts/login/", LoginView.as_view(authentication_form=accounts.SignInForm), name="login"
    ),
    path(
        "accounts/password_reset/done/",
        PasswordResetDoneView.as_view(extra_context={"local_mail": settings.LOCAL_MAIL}),
        name="password_reset_done",
    ),
    path("accounts/", include("django.contrib.auth.urls")),
    path("accounts/signup/", accounts.signup, name="signup"),
    path("accounts/verify-email/", accounts.verify_email, name="verify-email"),
    path("accounts/profile/", accounts.account, name="account"),
    path("accounts/requests/<int:pk>/", accounts.decide, name="decide-access"),
    path("", include("sponsor_recommendation.pilot.run_urls")),
    path("health/", health, name="health"),
    path("api/", include("sponsor_recommendation.pilot.urls")),
]
