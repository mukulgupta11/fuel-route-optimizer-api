import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .services import RouteOptimizationError, build_optimized_route


@csrf_exempt
@require_http_methods(["POST"])
def optimize_route_view(request):
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
        if not isinstance(payload, dict):
            raise RouteOptimizationError("Request body must be a JSON object.")
        result = build_optimized_route(payload)
    except json.JSONDecodeError:
        return JsonResponse(
            {"error": {"code": "invalid_json", "message": "Request body must be valid JSON."}},
            status=400,
        )
    except RouteOptimizationError as exc:
        return JsonResponse(
            {"error": {"code": exc.code, "message": str(exc)}},
            status=exc.status_code,
        )

    return JsonResponse(result, json_dumps_params={"separators": (",", ":")})
