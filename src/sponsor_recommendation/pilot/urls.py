from django.urls import path

from . import review_views, views

urlpatterns = [
    path("reviews/<int:pk>/", review_views.draft),
    path("reviews/<int:pk>/decision/", review_views.decision),
    path("briefs/", views.briefs),
    path("briefs/<int:pk>/", views.detail),
    path("briefs/<int:pk>/approve/", views.approve),
    path("briefs/<int:pk>/candidates/", views.candidates),
    path("roster/", views.roster),
]
