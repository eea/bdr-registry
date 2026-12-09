from django.db import migrations


def clear_passwords(apps, schema_editor):
    # Passwords live only in LDAP: drop the plain-text copies kept here.
    Account = apps.get_model("bdr_registry", "Account")
    Account.objects.exclude(password=None).update(password=None)


class Migration(migrations.Migration):

    dependencies = [
        ("bdr_registry", "0012_alter_company_linked_hdv_company"),
    ]

    operations = [
        migrations.RunPython(clear_passwords, migrations.RunPython.noop),
    ]
