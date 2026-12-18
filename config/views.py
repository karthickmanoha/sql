"""Health check endpoint for hosting providers (Render, load balancers)."""
from django.http import JsonResponse


def health_check(request):
    return JsonResponse({"status": "ok"})
