from django.http import JsonResponse
from rest_framework.decorators import api_view, throttle_classes
from .throttles import GeocodeThrottle
from .utils.geocode_services import forward_suggest, reverse_lookup


@api_view(["GET"])
@throttle_classes([GeocodeThrottle])
def places_suggest(request):
    q = request.GET.get("q", "")
    limit = int(request.GET.get("limit", 6))
    types = request.GET.get("types", "address,poi,place,locality,neighborhood")
    proximity = request.GET.get("proximity")  # "lng,lat"
    return JsonResponse({"results": forward_suggest(q, proximity, limit, types)})


@api_view(["GET"])
@throttle_classes([GeocodeThrottle])
def reverse_place(request):
    lat = float(request.GET["lat"])
    lng = float(request.GET["lng"])
    return JsonResponse({"result": reverse_lookup(lat, lng)})
