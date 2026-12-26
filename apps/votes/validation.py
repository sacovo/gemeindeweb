"""Number checks and title shortening for imported and manual vote results."""


def _is_non_negative_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def validate_result_numbers(
    yes_votes,
    no_votes,
    valid_votes,
    ballots_cast,
    eligible_voters,
    *,
    is_coupled_ballot=False,
    counted=True,
    label="",
):
    """Return a list of Swiss-German plausibility errors for one result row."""
    prefix = f"{label}: " if label else ""
    errors = []

    numeric_fields = (
        ("Ja-Stimmen", yes_votes),
        ("Nein-Stimmen", no_votes),
        ("Gültige Stimmen", valid_votes),
        ("Eingelegte Stimmzettel", ballots_cast),
        ("Stimmberechtigte", eligible_voters),
    )
    for field_label, value in numeric_fields:
        if value is not None and not _is_non_negative_int(value):
            errors.append(f"{prefix}{field_label} müssen eine ganze Zahl >= 0 sein.")

    if errors:
        return errors

    if not counted and yes_votes is None and no_votes is None:
        return errors

    if yes_votes is None and no_votes is None:
        if counted:
            errors.append(f"{prefix}Als ausgezählt markiert, aber ohne Ja- und Nein-Stimmen.")
        return errors

    if yes_votes is None or no_votes is None:
        errors.append(f"{prefix}Es müssen sowohl Ja- als auch Nein-Stimmen angegeben sein.")
        return errors

    total = yes_votes + no_votes

    if valid_votes is not None:
        if is_coupled_ballot:
            if total > valid_votes:
                errors.append(f"{prefix}Ja plus Nein ({total}) übersteigt die gültigen Stimmen ({valid_votes}).")
        elif total != valid_votes:
            errors.append(f"{prefix}Ja plus Nein ({total}) entspricht nicht den gültigen Stimmen ({valid_votes}).")

    if ballots_cast is not None:
        if valid_votes is not None and valid_votes > ballots_cast:
            errors.append(
                f"{prefix}Gültige Stimmen ({valid_votes}) übersteigen die eingelegten Stimmzettel ({ballots_cast})."
            )
        if total > ballots_cast:
            errors.append(f"{prefix}Ja plus Nein ({total}) übersteigt die eingelegten Stimmzettel ({ballots_cast}).")

    numerator = ballots_cast if ballots_cast is not None else valid_votes
    if eligible_voters is not None and numerator is not None:
        if eligible_voters == 0 and numerator > 0:
            errors.append(f"{prefix}Stimmbeteiligung nicht plausibel (0 Stimmberechtigte, aber {numerator} Stimmen).")
        elif eligible_voters > 0:
            turnout = (numerator * 100.0) / eligible_voters
            if turnout < 0 or turnout > 100:
                errors.append(f"{prefix}Stimmbeteiligung ({turnout:.1f} %) liegt ausserhalb von 0 bis 100 %.")

    return errors


def shorten_title(title, max_length=110):
    """Shorten overly long official titles cleanly at a word boundary."""
    text = " ".join((title or "").split())
    if len(text) <= max_length:
        return text
    cut = text[: max_length - 1].rsplit(" ", 1)[0].rstrip(" ,;:-–")
    if len(cut) < max_length // 2:
        cut = text[: max_length - 1].rstrip()
    return f"{cut}…"
