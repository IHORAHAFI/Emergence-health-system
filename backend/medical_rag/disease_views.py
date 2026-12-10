"""Medical information library (diseases and conditions).

Patients and the public only see entries a healthcare professional or administrator has
reviewed. Clinicians/admins also see pending entries (clearly marked) so they can review them.
"""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Disease


def can_review(user):
    """Administrators, or approved healthcare professionals."""
    if not user.is_authenticated:
        return False
    return user.is_superuser or user.role == "admin" or (user.role == "hospital" and user.is_approved)


def _visible(user):
    # every disease entry is shown to patients too (review status is kept for staff, not used to hide entries)
    return Disease.objects.all()


# Icon + colour per category, and a more specific icon for some diseases (Bootstrap Icons, no images)
CATEGORY_LOOK = {
    "infectious": ("bi-virus", "#16a34a"), "cardiovascular": ("bi-heart-pulse-fill", "#dc2626"),
    "respiratory": ("bi-lungs-fill", "#0891b2"), "neurological": ("bi-activity", "#7c3aed"),
    "injuries": ("bi-bandaid-fill", "#ea580c"), "childhood": ("bi-emoji-smile-fill", "#d97706"),
    "metabolic": ("bi-droplet-half", "#2563eb"), "pregnancy": ("bi-person-hearts", "#db2777"),
}
NAME_ICON = [("malaria", "bi-bug-fill"), ("road", "bi-car-front-fill"), ("burn", "bi-fire"),
             ("diabetes", "bi-droplet-fill"), ("stroke", "bi-lightning-charge-fill"), ("bleeding", "bi-droplet-fill"),
             ("asthma", "bi-wind"), ("measles", "bi-emoji-dizzy-fill"), ("cholera", "bi-cup-straw")]


def _look(d):
    icon, color = CATEGORY_LOOK.get(d.category, ("bi-journal-medical", "#1d4ed8"))
    n = d.name.lower()
    return next((i for k, i in NAME_ICON if k in n), icon), color


def disease_list(request):
    qs = _visible(request.user)
    q = request.GET.get("q", "").strip()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(description__icontains=q) | Q(symptoms__icontains=q)
                       | Q(causes__icontains=q))
    cat = request.GET.get("category", "")
    if cat:
        qs = qs.filter(category=cat)
    if request.GET.get("review") in ("pending", "approved") and can_review(request.user):
        qs = qs.filter(review_status=request.GET["review"])
    params = request.GET.copy()
    params.pop("page", None)
    base = _visible(request.user)
    categories = [(c, label, base.filter(category=c).count(), *CATEGORY_LOOK.get(c, ("bi-journal-medical", "#1d4ed8")))
                  for c, label in Disease.Category.choices]
    page = Paginator(qs.order_by("name"), 12).get_page(request.GET.get("page"))
    for d in page:
        d.icon, d.color = _look(d)
    # patients get the illustrated card layout; staff keep the plain list with review tools
    tpl = "medical/disease_list_patient.html" if request.user.is_authenticated and request.user.role == "patient" \
        else "medical/disease_list.html"
    return render(request, tpl, {
        "page": page, "q": q, "category": cat,
        "categories": categories, "params": params.urlencode(), "reviewer": can_review(request.user),
        "pending_count": Disease.objects.filter(review_status="pending").count(),
        "hidden_count": 0})


def disease_detail(request, slug):
    d = get_object_or_404(_visible(request.user), slug=slug)
    return render(request, "medical/disease_detail.html", {
        "d": d, "reviewer": can_review(request.user),
        "related": _visible(request.user).filter(category=d.category).exclude(pk=d.pk)[:5]})


@login_required
@require_POST
def disease_review(request, slug):
    if not can_review(request.user):
        return HttpResponseForbidden("Only healthcare professionals and administrators can review entries.")
    d = get_object_or_404(Disease, slug=slug)
    if request.POST.get("decision") == "approve":
        d.review_status, d.reviewed_by, d.reviewed_at = Disease.Review.APPROVED, request.user, timezone.now()
        messages.success(request, f"'{d.name}' marked as clinically reviewed - now visible to patients.")
    else:
        d.review_status, d.reviewed_by, d.reviewed_at = Disease.Review.PENDING, None, None
        messages.info(request, f"'{d.name}' returned to pending review.")
    d.save()
    return redirect("disease_detail", slug=d.slug)


class DiseaseForm(forms.ModelForm):
    class Meta:
        model = Disease
        fields = ("name", "category", "description", "causes", "symptoms", "risk_factors", "diagnosis",
                  "treatment", "prevention", "warning_signs", "source_name", "source_url")
        widgets = {f: forms.Textarea(attrs={"rows": 3}) for f in (
            "description", "causes", "symptoms", "risk_factors", "diagnosis", "treatment", "prevention",
            "warning_signs")}
        labels = {"source_name": "Source (organisation and title)", "source_url": "Source link"}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        for f in self.fields.values():
            f.widget.attrs.setdefault("class", "form-select" if isinstance(f.widget, forms.Select) else "form-control")


@login_required
def disease_edit(request, slug=None):
    if not can_review(request.user):
        return HttpResponseForbidden("Only healthcare professionals and administrators can edit entries.")
    d = get_object_or_404(Disease, slug=slug) if slug else None
    form = DiseaseForm(request.POST or None, instance=d)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        # Any content change needs a fresh clinical review.
        obj.review_status, obj.reviewed_by, obj.reviewed_at = Disease.Review.PENDING, None, None
        obj.save()
        messages.success(request, f"'{obj.name}' saved.")
        return redirect("disease_detail", slug=obj.slug)
    return render(request, "medical/disease_form.html", {"form": form, "d": d})
