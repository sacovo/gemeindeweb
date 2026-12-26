from django.db import migrations

from apps.permits import defaults

FREEZE = """
CREATE FUNCTION permits_snapshot_is_final() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'A snapshot never changes';
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER permits_snapshot_is_final BEFORE UPDATE ON permits_snapshot
    FOR EACH ROW EXECUTE FUNCTION permits_snapshot_is_final();
"""
THAW = """
DROP TRIGGER permits_snapshot_is_final ON permits_snapshot;
DROP FUNCTION permits_snapshot_is_final();
"""


def create_defaults(apps, schema_editor):
    defaults.create(apps.get_model("permits", "ProjectKind"), apps.get_model("permits", "Requirement"))


class Migration(migrations.Migration):
    dependencies = [("permits", "0001_initial")]
    operations = [
        migrations.RunPython(create_defaults, migrations.RunPython.noop),
        migrations.RunSQL(FREEZE, THAW),
    ]
