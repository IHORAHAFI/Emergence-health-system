from rest_framework import permissions, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response

from .models import Ambulance
from .serializers import AmbulanceLocationSerializer, AmbulanceSerializer


class DispatcherOrReadOnly(permissions.BasePermission):
    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS or view.action == "update_location":
            return True
        return request.user.is_superuser or getattr(request.user, "role", "") in ("admin", "operator")


class AmbulanceViewSet(viewsets.ModelViewSet):
    queryset = Ambulance.objects.select_related("base_hospital", "driver")
    serializer_class = AmbulanceSerializer
    permission_classes = [permissions.IsAuthenticated, DispatcherOrReadOnly]

    @action(detail=False, methods=["get"])
    def mine(self, request):
        amb = Ambulance.objects.filter(driver=request.user).first()
        if not amb:
            raise NotFound("No ambulance assigned to you")
        return Response(AmbulanceSerializer(amb).data)

    @action(detail=False, methods=["post"], url_path="mine/location")
    def update_location(self, request):
        """Paramedic app posts GPS position periodically."""
        amb = Ambulance.objects.filter(driver=request.user).first()
        if not amb:
            raise NotFound("No ambulance assigned to you")
        ser = AmbulanceLocationSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        from emergency import journey
        try:
            journey.real_gps(amb, ser.validated_data["latitude"], ser.validated_data["longitude"])
        except journey.JourneyError as e:
            raise ValidationError(str(e))
        # during an assignment the status follows the emergency, it is not set by hand
        if ser.validated_data.get("status") in ("available", "offline") \
                and not amb.assignments.filter(released_at__isnull=True).exists():
            amb.status = ser.validated_data["status"]
            amb.save(update_fields=["status"])
        return Response(AmbulanceSerializer(amb).data)
