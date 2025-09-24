from django.db import models

class TimeStampedModel(models.Model):
    """공통 타임스탬프 모델"""
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

class Configuration(models.Model):
    """시스템 설정 모델"""
    key = models.CharField(max_length=100, unique=True)
    value = models.TextField()
    description = models.CharField(max_length=200, blank=True)

    def __str__(self):
        return f"{self.key}: {self.value}"