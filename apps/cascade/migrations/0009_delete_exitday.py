from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("cascade", "0008_exit_days_to_hours")]

    operations = [migrations.DeleteModel(name="ExitDay")]
