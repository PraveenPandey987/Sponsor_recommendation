from django.urls import path

from . import delivery_views, outcomes, outreach, reporting, review_views, views

urlpatterns = [
    path("pilot/report/", reporting.report),
    path("slots/<int:pk>/views/", reporting.record_view, name="slot-view"),
    path("briefs/<int:pk>/outcome/", outcomes.outcome),
    path("slots/<int:pk>/outreach/", outreach.confirm_send),
    path("deliveries/<int:pk>/slots/", delivery_views.slots),
    path("deliveries/<int:pk>/cards/", delivery_views.slots, {"html": True}, name="delivery-cards"),
    path("slots/<int:pk>/", delivery_views.slot_detail),
    path("slots/<int:pk>/recognition/", delivery_views.recognize, name="slot-recognition"),
    path("briefs/<int:pk>/delivery/", delivery_views.publish),
    path("reviews/<int:pk>/", review_views.draft),
    path("reviews/<int:pk>/decision/", review_views.decision),
    path("briefs/", views.briefs),
    path("briefs/<int:pk>/", views.detail),
    path("briefs/<int:pk>/approve/", views.approve),
    path("briefs/<int:pk>/candidates/", views.candidates),
    path("roster/", views.roster),
]
