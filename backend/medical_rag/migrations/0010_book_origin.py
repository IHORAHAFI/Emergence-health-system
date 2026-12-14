from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("medical_rag", "0009_register_intent_model")]
    operations = [
        migrations.AlterField(
            model_name="knowledgedocument", name="origin",
            field=models.CharField(choices=[
                ("corpus", "Corpus file (medical_rag/corpus)"), ("builtin", "Built-in first-aid notes"),
                ("library", "Disease library entry"), ("medline", "MedlinePlus health topic"),
                ("book", "Section of a medical book"), ("admin", "Added in admin")], default="admin", max_length=10)),
    ]
