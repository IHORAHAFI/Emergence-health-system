from django.db import migrations


def load(apps, schema_editor):
    from medical_rag.disease_library import load as load_entries
    load_entries(apps.get_model("medical_rag", "Disease"))  # only adds entries that do not exist yet


class Migration(migrations.Migration):
    dependencies = [("medical_rag", "0006_disease_category_pregnancy")]
    operations = [migrations.RunPython(load, migrations.RunPython.noop)]
