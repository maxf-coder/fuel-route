from django.http import JsonResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from stations.serializers import RouteRequestSerializer
from stations.services.geocoding import GeocodingError, GeocodingServiceError
from stations.services.route_planning import build_route_plan
from stations.services.routing import RoutingError, RoutingServiceError


def _place(place) -> dict:
    return {
        "input": place.input,
        "label": place.label,
        "lat": round(place.lat, 6),
        "lon": round(place.lon, 6),
    }


def _stop(stop) -> dict:
    return {
        "opis_id": stop.opis_id,
        "name": stop.name,
        "address": stop.address,
        "city": stop.city,
        "state": stop.state,
        "lat": round(stop.lat, 6),
        "lon": round(stop.lon, 6),
        "price": round(stop.price, 5),
        "mile_marker": round(stop.mile_marker, 2),
        "gallons": round(stop.gallons, 2),
        "cost": round(stop.cost, 2),
    }


def health(request):
    """Liveness probe used by preview tools and uptime checks."""
    return JsonResponse({"status": "ok"})


class RouteAPIView(APIView):
    """Plan a US driving route and its cheapest fuel stops."""

    def post(self, request):
        serializer = RouteRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            result = build_route_plan(
                serializer.validated_data["start"],
                serializer.validated_data["finish"],
            )
        except GeocodingError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except GeocodingServiceError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except RoutingError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        except RoutingServiceError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not result.fuel.feasible:
            return Response(
                {"detail": result.fuel.reason or "No feasible fuel plan."},
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        route = result.route
        fuel = result.fuel
        return Response(
            {
                "start": _place(result.start),
                "finish": _place(result.finish),
                "distance_miles": round(route.distance_miles, 2),
                "duration_seconds": int(round(route.duration_seconds)),
                "route": {
                    "type": "Feature",
                    "geometry": {
                        "type": "LineString",
                        "coordinates": [
                            [round(lon, 6), round(lat, 6)]
                            for lon, lat in route.coordinates
                        ],
                    },
                    "properties": {},
                },
                "fuel_stops": [_stop(stop) for stop in fuel.stops],
                "total_cost": round(fuel.total_cost, 2),
                "total_gallons": round(fuel.total_gallons, 2),
                "total_gallons_purchased": round(
                    fuel.total_gallons_purchased, 2
                ),
                "feasible": True,
            },
            status=status.HTTP_200_OK,
        )
