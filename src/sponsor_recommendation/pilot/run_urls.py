from django.urls import path

from . import dashboard, run_views

urlpatterns = [
    path("portal/briefs/<int:pk>/", dashboard.dashboard, name="discovery-dashboard"),
    path("api/briefs/<int:pk>/runs/", run_views.runs, name="brief-runs"),
    path("api/runs/<int:pk>/", run_views.status, name="run-status"),
    path("api/runs/<int:pk>/retry/", run_views.retry, name="retry-run"),
]
