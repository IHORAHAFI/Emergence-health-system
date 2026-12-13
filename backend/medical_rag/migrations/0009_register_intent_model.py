"""Lists the trained intent model that ships with the code as a CANDIDATE. It is not used until an administrator
approves it (Django admin > Model versions, or manage.py approve_model)."""
import hashlib
import json
from pathlib import Path

from django.conf import settings
from django.db import migrations

VERSION = "20261213-134608"


def register(apps, schema_editor):
    folder = Path(settings.BASE_DIR) / "ai_training" / "models"
    model, report = folder / f"intent-{VERSION}.joblib", folder / f"intent-{VERSION}.json"
    if not (model.exists() and report.exists()):
        return
    data = json.loads(report.read_text(encoding="utf-8"))
    apps.get_model("medical_rag", "ModelVersion").objects.get_or_create(
        kind="intent", version=VERSION,
        defaults={"artifact": model.name, "sha256": hashlib.sha256(model.read_bytes()).hexdigest(),
                  "metrics": data["metrics"], "gate": data["gate"], "data_info": data["data"], "status": "candidate"})


class Migration(migrations.Migration):
    dependencies = [("medical_rag", "0008_medlineplus_origin")]
    operations = [migrations.RunPython(register, migrations.RunPython.noop)]
