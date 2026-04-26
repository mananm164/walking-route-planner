from rest_framework.throttling import AnonRateThrottle


class GeocodeThrottle(AnonRateThrottle):
    scope = "geocode"
