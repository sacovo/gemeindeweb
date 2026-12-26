"""Bookings occupy units of a building. The database keeps that up to date itself, so no code path can forget it."""

from django.db import migrations

FORWARD = """
CREATE FUNCTION rooms_units(root bigint) RETURNS SETOF bigint LANGUAGE sql STABLE AS $$
    WITH RECURSIVE tree AS (
        SELECT id FROM rooms_space WHERE id = root
        UNION
        SELECT s.id FROM rooms_space s JOIN tree ON s.parent_id = tree.id
    )
    SELECT id FROM tree WHERE NOT EXISTS (SELECT 1 FROM rooms_space part WHERE part.parent_id = tree.id)
$$;

CREATE FUNCTION rooms_occupy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        DELETE FROM rooms_slot WHERE booking_id = NEW.id;
    END IF;
    IF NEW.status = 'confirmed' THEN
        INSERT INTO rooms_slot (booking_id, unit_id, during)
        SELECT NEW.id, unit, tstzrange(
            NEW.starts_at - make_interval(mins => NEW.setup_minutes),
            NEW.ends_at + make_interval(mins => NEW.cleanup_minutes), '[)')
        FROM rooms_units(NEW.space_id) AS unit;
    END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER rooms_occupy AFTER INSERT OR UPDATE OF
    space_id, starts_at, ends_at, setup_minutes, cleanup_minutes, status ON rooms_booking
    FOR EACH ROW EXECUTE FUNCTION rooms_occupy();

-- A hall was divided, or parts were joined: write the slots of all its bookings again.
CREATE FUNCTION rooms_settle(member bigint) RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    top bigint := member;
    above bigint;
    spaces bigint[];
BEGIN
    LOOP
        SELECT parent_id INTO above FROM rooms_space WHERE id = top;
        EXIT WHEN above IS NULL OR above = member;
        top := above;
    END LOOP;
    WITH RECURSIVE tree AS (
        SELECT id FROM rooms_space WHERE id = top
        UNION
        SELECT s.id FROM rooms_space s JOIN tree ON s.parent_id = tree.id
    )
    SELECT array_agg(id) INTO spaces FROM tree;
    DELETE FROM rooms_slot USING rooms_booking b WHERE booking_id = b.id AND b.space_id = ANY (spaces);
    INSERT INTO rooms_slot (booking_id, unit_id, during)
    SELECT b.id, unit, tstzrange(
        b.starts_at - make_interval(mins => b.setup_minutes),
        b.ends_at + make_interval(mins => b.cleanup_minutes), '[)')
    FROM rooms_booking b, rooms_units(b.space_id) AS unit
    WHERE b.space_id = ANY (spaces) AND b.status = 'confirmed';
END $$;

CREATE FUNCTION rooms_divide() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.parent_id IS NOT DISTINCT FROM NEW.parent_id THEN
        RETURN NULL;
    END IF;
    IF TG_OP <> 'INSERT' AND OLD.parent_id IS NOT NULL THEN
        PERFORM rooms_settle(OLD.parent_id);
    END IF;
    IF TG_OP <> 'DELETE' AND NEW.parent_id IS NOT NULL THEN
        PERFORM rooms_settle(NEW.parent_id);
    ELSIF TG_OP = 'UPDATE' THEN
        PERFORM rooms_settle(NEW.id);
    END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER rooms_divide AFTER INSERT OR DELETE OR UPDATE OF parent_id ON rooms_space
    FOR EACH ROW EXECUTE FUNCTION rooms_divide();
"""
BACKWARD = """
DROP TRIGGER rooms_divide ON rooms_space;
DROP TRIGGER rooms_occupy ON rooms_booking;
DROP FUNCTION rooms_divide();
DROP FUNCTION rooms_settle(bigint);
DROP FUNCTION rooms_occupy();
DROP FUNCTION rooms_units(bigint);
"""


class Migration(migrations.Migration):
    dependencies = [("rooms", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, BACKWARD)]
