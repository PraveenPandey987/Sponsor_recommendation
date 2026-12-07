from django.urls import path

from . import dashboard, operations, portal_outreach, reporting, run_views

urlpatterns = [
    path("api/pilot/operations/", operations.operations, name="operations"),
    path("portal/report/", reporting.report, {"html": True}, name="pilot-report"),
    path("portal/slots/<int:pk>/outreach/", portal_outreach.confirm, name="portal-outreach"),
    path("portal/briefs/<int:pk>/", dashboard.dashboard, name="discovery-dashboard"),
    path("api/briefs/<int:pk>/runs/", run_views.runs, name="brief-runs"),
    path("api/runs/<int:pk>/", run_views.status, name="run-status"),
    path("api/runs/<int:pk>/retry/", run_views.retry, name="retry-run"),
]
