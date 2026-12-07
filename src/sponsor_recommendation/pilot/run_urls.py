from django.urls import path

from . import run_views

urlpatterns = [
    path("api/briefs/<int:pk>/runs/", run_views.runs, name="brief-runs"),
    path("api/runs/<int:pk>/", run_views.status, name="run-status"),
    path("api/runs/<int:pk>/retry/", run_views.retry, name="retry-run"),
]
