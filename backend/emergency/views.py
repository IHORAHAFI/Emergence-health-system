from django.db.models import Q
from rest_framework import mixins, permissions, status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from ai_recommendation.priority import predict_priority
from ai_recommendation.recommender import recommend_hospitals
from . import dispatch_center as dc, services
from .models import EmergencyRequest
from .serializers import (ConfirmSerializer, DispatchSerializer, EmergencyCreateSerializer, EmergencySerializer,
                          PriorityOverrideSerializer, StatusUpdateSerializer)

STAFF = ("admin", "operator")


class EmergencyViewSet(mixins.CreateModelMixin, mixins.ListModelMixin,
                       mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    permission_classes = [permissions.IsAuthenticated]

    def _out(self, em):
        return EmergencySerializer(em, context=self.get_serializer_context()).data

    def get_serializer_class(self):
        return EmergencyCreateSerializer if self.action == "create" else EmergencySerializer

    def get_queryset(self):
        u = self.request.user
        qs = EmergencyRequest.objects.select_related(
            "patient", "assigned_hospital", "assigned_ambulance", "verification").prefetch_related("logs")
        if u.role in STAFF or u.is_superuser:
            pass
        elif u.role == "hospital":
            if not u.is_approved or not u.hospital_id:
                return qs.none()
            qs = qs.filter(assigned_hospital_id=u.hospital_id)
        elif u.role == "paramedic":
            qs = qs.filter(assigned_ambulance__driver=u)
        else:
            qs = qs.filter(patient=u)
        if self.request.query_params.get("active") == "1":
            qs = qs.exclude(status__in=["completed", "cancelled"])
        return qs

    def create(self, request, *args, **kwargs):
        if request.user.role != "patient":
            raise PermissionDenied("Only patient accounts can request emergency assistance")
        ser = EmergencyCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        try:
            data = dict(ser.validated_data)
            # without a location no ambulance can be sent automatically: an operator calls the patient first
            em = services.create_emergency(request.user, data, auto_dispatch=data.get("location_source") != "none")
        except services.DuplicateEmergency as dup:
            return Response({"detail": str(dup), "existing": self._out(dup.existing)},
                            status=status.HTTP_409_CONFLICT)
        return Response(self._out(em), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def status(self, request, pk=None):
        em = self.get_object()
        ser = StatusUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        new = ser.validated_data["status"]
        u = request.user
        if u.role == "patient" and new != "cancelled":
            raise PermissionDenied("Patients can only cancel")
        if u.role == "hospital" and new not in ("arrived", "completed"):
            raise PermissionDenied("Hospital staff can only confirm arrival / completion")
        try:
            services.update_status(em, new, u, ser.validated_data["note"])
        except ValueError as e:
            raise ValidationError(str(e))
        return Response(self._out(em))

    @action(detail=True, methods=["post"])
    def location(self, request, pk=None):
        """Patient's phone sends its live GPS position for its own open emergency."""
        from . import location as loc
        em = self.get_object()
        if em.patient_id != request.user.id:
            raise PermissionDenied("Only the patient can share their own location.")
        d = request.data
        try:
            st, stored = loc.update(em, request.user, d.get("latitude"), d.get("longitude"), d.get("accuracy"),
                                    d.get("timestamp"), d.get("source", "gps"))
        except loc.LocationError as e:
            raise ValidationError(str(e))
        return Response({"location": st, "stored": stored})

    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        """Operator takes responsibility: stops this request's siren (others keep ringing)."""
        if request.user.role not in STAFF and not request.user.is_superuser:
            raise PermissionDenied("Only emergency operators can accept requests.")
        try:
            em = services.accept_emergency(self.get_object(), request.user)
        except ValueError as e:
            raise ValidationError(str(e))
        return Response(self._out(em))

    @action(detail=True, methods=["post"])
    def message(self, request, pk=None):
        """Short message between the patient and the team handling THIS emergency (stored as notifications)."""
        from notifications.services import notify_user
        em = self.get_object()  # scoped: patients only their own, staff only what they may see
        text = str(request.data.get("text", "")).strip()[:1000]
        if not text:
            raise ValidationError("Type a message.")
        u = request.user
        name = u.get_full_name() or u.username
        if u.role == "patient":
            services.patient_message(em, u, text)
        else:
            notify_user(em.patient, f"Message from the {u.get_role_display().lower()} - {em.reference}",
                        f"{name}: {text}", em)
            services.log_status(em, f"Message from {u.get_role_display()}: {text[:200]}", u)
            services.nudge_operators(em)
        return Response({"status": "sent"})

    @action(detail=True, methods=["post"])
    def confirm(self, request, pk=None):
        """The patient's own answer: confirmed / cancelled / unable. Optional - silence changes nothing."""
        from . import verification
        ser = ConfirmSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        em = self.get_object()
        try:
            verification.confirm(em, request.user, ser.validated_data["answer"])
        except PermissionError as e:
            raise PermissionDenied(str(e))
        except ValueError as e:
            raise ValidationError(str(e))
        return Response(self._out(self.get_object()))

    @action(detail=True, methods=["post"])
    def verify(self, request, pk=None):
        """Operator asks for the verification to run again (e.g. after it failed)."""
        if request.user.role not in STAFF and not request.user.is_superuser:
            raise PermissionDenied()
        from . import verification
        em = self.get_object()
        verification.request(em, "operator")
        services.log_status(em, "Verification restarted", request.user)
        return Response(self._out(em))

    @action(detail=True, methods=["post"])
    def ask(self, request, pk=None):
        """Operator asks the patient for more information."""
        if request.user.role not in STAFF and not request.user.is_superuser:
            raise PermissionDenied()
        try:
            services.request_info(self.get_object(), request.user, str(request.data.get("question", "")))
        except ValueError as e:
            raise ValidationError(str(e))
        return Response({"status": "sent"})

    @action(detail=True, methods=["post"])
    def override_priority(self, request, pk=None):
        if request.user.role not in STAFF:
            raise PermissionDenied()
        em = self.get_object()
        ser = PriorityOverrideSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        em.priority = ser.validated_data["priority"]
        em.priority_overridden = True
        em.triage_method = "operator"
        if em.location_source != "none":
            em.recommendations = recommend_hospitals(em.latitude, em.longitude, em.emergency_type, em.priority)
        em.save()
        services.log_status(em, f"Priority overridden to {em.priority}", request.user)
        return Response(self._out(em))

    @action(detail=True, methods=["post"], url_path="dispatch")
    def redispatch(self, request, pk=None):
        """Operator (re)dispatch, optionally choosing a specific hospital."""
        if request.user.role not in STAFF:
            raise PermissionDenied()
        em = self.get_object()
        ser = DispatchSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        if em.status not in ("pending", "assigned"):
            raise ValidationError("Only pending or assigned emergencies can be (re)dispatched.")
        if not dc.auto_dispatch_enabled():
            raise ValidationError("Use send-ambulance: an operator must choose and confirm the ambulance.")
        services.dispatch(em, ser.validated_data.get("hospital_id"), request.user)
        return Response(self._out(em))

    def _dispatcher(self):
        if not dc.is_dispatcher(self.request.user):
            raise PermissionDenied("Only operators and administrators can do this.")
        return self.get_object()

    @action(detail=True, methods=["get"], url_path="dispatch-state")
    def dispatch_state(self, request, pk=None):
        return Response(dc.state(self._dispatcher()))

    @action(detail=True, methods=["post"])
    def assess(self, request, pk=None):
        """Operator records whether an ambulance is needed."""
        em, d = self._dispatcher(), request.data
        try:
            dc.assess(em, request.user, d.get("outcome"), d.get("reason"), d.get("evidence") or [], d.get("missing"),
                      d.get("notes"))
        except ValueError as e:
            raise ValidationError({"detail": str(e)})
        return Response(dc.state(em), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"])
    def note(self, request, pk=None):
        """Operator adds a note to the history."""
        em, text = self._dispatcher(), str(request.data.get("text", "")).strip()[:200]
        if not text:
            raise ValidationError("Write a note.")
        services.log_status(em, f"Note: {text}", request.user)
        services.nudge_operators(em)
        return Response({"status": "saved"}, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="send-ambulance")
    def send_ambulance(self, request, pk=None):
        """SEND AMBULANCE TO PATIENT."""
        em, d = self._dispatcher(), request.data
        try:
            _auth, created = dc.send(em, request.user, d.get("ambulance"), d.get("reason"), d.get("request_key"),
                                     d.get("confirmed"), d.get("location_note"), d.get("hospital"), d.get("replace"))
        except dc.DispatchError as e:
            code = status.HTTP_409_CONFLICT if e.code != "not_ready" else status.HTTP_400_BAD_REQUEST
            return Response({"detail": str(e), "code": e.code}, status=code)
        em = self.get_object()
        return Response({**dc.state(em), "created": created},
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@api_view(["POST"])
def ai_preview(request):
    """Preview AI priority + hospital suggestions without creating a request."""
    d = request.data
    try:
        lat, lng = float(d["latitude"]), float(d["longitude"])
    except (KeyError, ValueError, TypeError):
        raise ValidationError("latitude and longitude are required")
    priority, conf = predict_priority(d)
    return Response({"priority": priority, "confidence": conf,
                     "hospitals": recommend_hospitals(lat, lng, d.get("emergency_type", "other"), priority)})
