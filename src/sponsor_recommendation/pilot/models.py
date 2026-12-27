from django.conf import settings
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone


class PilotAccess(models.Model):
    """Staff remains authoritative for lead access. Legacy users retain owner access."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    owner = models.BooleanField(default=True)
    verified_email = models.EmailField(null=True)

    requested_at = models.DateTimeField(null=True)
    decided_at = models.DateTimeField(null=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, related_name="+", null=True, on_delete=models.SET_NULL
    )
    approved = models.BooleanField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower("verified_email"), name="unique_verified_recovery_email"),
        ]

    @classmethod
    def can_own(cls, user):
        return getattr(getattr(user, "pilotaccess", None), "owner", True)


class Brief(models.Model):
    revision = models.PositiveIntegerField(default=1)
    enrolled_at = models.DateTimeField(auto_now_add=True, null=True)
    reviewers = models.ManyToManyField(
        settings.AUTH_USER_MODEL, related_name="assigned_briefs", blank=True
    )
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    brand = models.CharField(max_length=200)
    cohort = models.CharField(max_length=16)
    niche = models.CharField(max_length=200)
    details = models.JSONField()
    approved = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(Lower("brand"), name="unique_pilot_brand")]

    def payload(self):
        return dict(self.details, brand=self.brand, cohort=self.cohort, niche=self.niche)


class Candidate(models.Model):
    assessment = models.ForeignKey(
        "Qualification", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    brief = models.ForeignKey(Brief, on_delete=models.CASCADE, related_name="candidates")
    channel_id = models.CharField(max_length=128)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["brief", "channel_id"], name="candidate_per_brief")
        ]


class DiscoveryHit(models.Model):
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE, related_name="hits")
    track = models.CharField(max_length=1)
    kind = models.CharField(max_length=16)
    query = models.TextField()
    language = models.CharField(max_length=32)
    video_id = models.CharField(max_length=128)
    published_on = models.DateField()
    title = models.TextField()
    timestamp = models.PositiveIntegerField(null=True)
    disclosure = models.TextField(null=True)
    advertiser = models.TextField(null=True)
    product = models.TextField(null=True)
    reviewed_on = models.DateField()
    fit_evidence = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["candidate", "track", "kind", "query", "language", "video_id"],
                name="unique_discovery_hit",
            )
        ]


class Qualification(models.Model):
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE, related_name="assessments")
    cutoff = models.DateField()
    digest = models.CharField(max_length=64)
    result = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["candidate", "cutoff", "digest"], name="unique_qualification_revision"
            )
        ]


class ScoringProfile(models.Model):
    version = models.CharField(max_length=128, primary_key=True)
    package = models.JSONField()
    frozen = models.BooleanField(default=False)

    @classmethod
    def for_ranking(cls, version):
        try:
            return cls.objects.get(pk=version, frozen=True)
        except cls.DoesNotExist as exc:
            raise ValueError("Ranking requires a frozen scoring profile.") from exc


class CardReview(models.Model):
    assessment = models.ForeignKey(Qualification, on_delete=models.PROTECT, related_name="reviews")
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    profile = models.ForeignKey(ScoringProfile, null=True, on_delete=models.PROTECT)
    status = models.CharField(max_length=64)
    reason = models.TextField(blank=True)
    decision = models.JSONField(default=dict)
    seconds = models.PositiveIntegerField(default=0)
    recorded_at = models.DateTimeField(auto_now_add=True)


class Delivery(models.Model):
    followup_closed_at = models.DateTimeField(null=True)
    diagnostics = models.JSONField(null=True)
    finalized_at = models.DateTimeField(auto_now_add=True, null=True)
    brief = models.OneToOneField(Brief, on_delete=models.PROTECT)
    profile = models.ForeignKey(ScoringProfile, on_delete=models.PROTECT)
    delivered_at = models.DateTimeField(null=True)
    reason = models.TextField(blank=True)
    unfilled = models.PositiveSmallIntegerField()


class Slot(models.Model):
    recognition = models.CharField(max_length=6, null=True)
    recognized_at = models.DateTimeField(null=True)
    delivery = models.ForeignKey(Delivery, on_delete=models.PROTECT, related_name="slots")
    review = models.ForeignKey(CardReview, on_delete=models.PROTECT)
    channel_id = models.CharField(max_length=128)
    bucket = models.PositiveSmallIntegerField()
    rank = models.PositiveSmallIntegerField()
    evidence = models.JSONField()
    prior_match = models.BooleanField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["delivery", "channel_id"], name="one_channel_per_delivery"
            ),
            models.UniqueConstraint(
                fields=["delivery", "bucket", "rank"], name="one_rank_per_bucket"
            ),
        ]


class Outreach(models.Model):
    slot = models.ForeignKey(Slot, related_name="outreach", on_delete=models.PROTECT)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    request_key = models.CharField(max_length=128)
    sent_on = models.DateField()
    channel = models.CharField(max_length=80)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["slot", "request_key"], name="outreach_retry_per_slot")
        ]


class CardView(models.Model):
    slot = models.ForeignKey(Slot, on_delete=models.PROTECT, related_name="view_events")
    event_id = models.CharField(max_length=128)
    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["slot", "event_id"], name="view_event_per_slot")
        ]


class DiscoveryRun(models.Model):
    """One leased, resumable worker job per approved brief revision."""

    created_at = models.DateTimeField(default=timezone.now)
    first_claimed_at = models.DateTimeField(null=True)
    deferrals = models.PositiveIntegerField(default=0)
    brief = models.ForeignKey(Brief, on_delete=models.PROTECT, related_name="runs")
    revision = models.PositiveIntegerField()
    cutoff = models.DateField()
    algorithm_version = models.CharField(max_length=64)
    status = models.CharField(max_length=20, default="queued")
    stage = models.CharField(max_length=24, default="discovery")
    query_index = models.PositiveIntegerField(default=0)
    page_token = models.TextField(blank=True)
    last_candidate_id = models.PositiveBigIntegerField(default=0)
    evidence_target = models.PositiveIntegerField(default=10)
    video_recheck = models.ForeignKey(Qualification, null=True, on_delete=models.PROTECT)
    lease_token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)
    error = models.CharField(max_length=64, blank=True)
    failure_stage = models.CharField(max_length=24, blank=True)
    retryable = models.BooleanField(default=False)
    retry_at = models.DateTimeField(null=True)
    attempts = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["brief", "revision"], name="discovery_per_brief_revision"
            )
        ]


class SourceUsage(models.Model):
    brief = models.ForeignKey(Brief, on_delete=models.CASCADE)
    run = models.ForeignKey(DiscoveryRun, null=True, related_name="usage", on_delete=models.CASCADE)
    source = models.CharField(max_length=64)
    reads = models.PositiveBigIntegerField(default=0)
    records = models.PositiveBigIntegerField(default=0)
    cache_hits = models.PositiveBigIntegerField(default=0)
    tokens = models.PositiveBigIntegerField(default=0)
    metered_responses = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "source"], name="source_usage_per_run"),
            models.UniqueConstraint(
                fields=["brief", "source"],
                condition=models.Q(run__isnull=True),
                name="manual_usage_per_brief",
            ),
        ]


class SourceObservation(models.Model):
    brief = models.ForeignKey(Brief, on_delete=models.CASCADE, related_name="observations")
    source = models.CharField(max_length=64)
    external_id = models.CharField(max_length=255)
    locator = models.TextField()
    language = models.CharField(max_length=64, blank=True)
    observed_at = models.DateTimeField()
    revision = models.CharField(max_length=64)
    outcome = models.CharField(max_length=32)
    uses = models.JSONField()
    expires_at = models.DateTimeField(db_index=True)
    removed_at = models.DateTimeField(null=True)
    payload = models.JSONField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["brief", "source", "external_id", "revision"], name="unique_source_revision"
            )
        ]

    def permits(self, use):
        from django.utils import timezone

        from .evidence import allowed

        return (
            self.removed_at is None
            and self.expires_at > timezone.now()
            and use in self.uses
            and allowed(self.source, use)
        )

    def read(self, use="display"):
        return self.payload if self.permits(use) else None


class ReferenceExample(models.Model):
    """A pointer to an original source and a blind human judgment. Never copy source text."""

    source = models.ForeignKey(SourceObservation, on_delete=models.CASCADE)
    video = models.ForeignKey(SourceObservation, related_name="+", on_delete=models.CASCADE)
    brief_revision = models.PositiveIntegerField()
    selector = models.CharField(max_length=255)
    task = models.CharField(max_length=20)
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    truth = models.CharField(max_length=20, blank=True)
    language = models.CharField(max_length=32, blank=True)
    format = models.CharField(max_length=16, blank=True)
    code_switching = models.BooleanField(null=True)
    seconds = models.PositiveIntegerField(default=0)
    recorded_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "brief_revision", "task", "selector"],
                name="unique_pilot_example",
            )
        ]
