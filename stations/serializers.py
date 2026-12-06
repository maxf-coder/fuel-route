from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    """``start`` and ``finish`` are free text or ``"lat,lon"`` strings."""

    start = serializers.CharField(allow_blank=False, trim_whitespace=True)
    finish = serializers.CharField(allow_blank=False, trim_whitespace=True)
