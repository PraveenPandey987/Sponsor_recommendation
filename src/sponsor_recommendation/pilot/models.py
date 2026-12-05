from django.conf import settings
from django.db import models
from django.db.models.functions import Lower


class Brief(models.Model):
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
