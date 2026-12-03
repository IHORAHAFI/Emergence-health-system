from django.contrib import admin

from .models import AmbulanceAssessment, DispatchAuthorization, EmergencyRequest, EmergencyVerification, StatusLog, VerificationRun


class StatusLogInline(admin.TabularInline):
    model = StatusLog
    extra = 0
    readonly_fields = ("status", "note", "by", "at")
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(EmergencyRequest)
class EmergencyAdmin(admin.ModelAdmin):
    list_display = ("reference", "patient", "emergency_type", "priority", "triage_method", "status",
                    "assigned_hospital", "assigned_ambulance", "is_simulated", "created_at")
    list_filter = ("status", "priority", "emergency_type", "triage_method", "is_simulated")
    search_fields = ("reference", "patient__username", "patient__last_name", "description")
    readonly_fields = ("reference",)
    inlines = [StatusLogInline]


class ReadOnlyAdmin(admin.ModelAdmin):
    """Audit data: can be read, never edited."""
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AmbulanceAssessment)
class AssessmentAdmin(ReadOnlyAdmin):
    list_display = ("emergency", "outcome", "operator", "reason", "created_at")


@admin.register(DispatchAuthorization)
class AuthorizationAdmin(ReadOnlyAdmin):
    list_display = ("emergency", "assignment", "operator", "reason", "authorized_at")


@admin.register(EmergencyVerification)
class VerificationAdmin(ReadOnlyAdmin):
    list_display = ("emergency", "status", "assessed_priority", "confirmation", "verified_at", "error")
    list_filter = ("status", "assessed_priority")


@admin.register(VerificationRun)
class VerificationRunAdmin(ReadOnlyAdmin):
    list_display = ("verification", "trigger", "status", "error", "finished_at")
    list_filter = ("status", "trigger")
