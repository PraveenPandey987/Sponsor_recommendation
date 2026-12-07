from django import forms

from .product_profiles import valid_taxonomy


class BriefFields(forms.Form):
    brand = forms.CharField(max_length=200)
    cohort = forms.ChoiceField(
        choices=[("established", "Established"), ("zero_to_one", "Zero-to-one")]
    )
    niche = forms.CharField(max_length=200)


def approval_errors(data):
    enrollment = BriefFields(data)
    errors = enrollment.errors.get_json_data()
    if "taxonomy" in data and not valid_taxonomy(data["taxonomy"]):
        errors["taxonomy"] = "Use category IDs and versions from the pinned taxonomy snapshot."
    for field in (
        "product",
        "category",
        "price_tier",
        "buyer",
        "problem",
        "activity",
        "region",
        "boundary",
        "in_scope",
        "out_of_scope",
    ):
        if not isinstance(data.get(field), str) or not data[field].strip():
            errors[field] = "A nonempty string is required."
    if data.get("placement_format") not in ("Long-form", "Shorts", "Either"):
        errors["placement_format"] = "Choose Long-form, Shorts, or Either."
    for field in ("languages", "prior_shortlist", "rivals"):
        values = data.get(field, [] if field != "languages" else None)
        if not isinstance(values, list) or any(
            not isinstance(v, str) or not v.strip() for v in values
        ):
            errors[field] = "Provide a list of nonempty strings."
        elif field == "languages" and not values:
            errors[field] = "Choose at least one buyer language."
    if "languages" not in errors:
        translations = data.get("search_phrases", {})
        if not isinstance(translations, dict):
            errors["search_phrases"] = "Supply translated problem and activity by language."
        else:
            for index, language in enumerate(data["languages"]):
                if index == 0 and language not in translations:
                    continue
                terms = translations.get(language)
                if not isinstance(terms, dict) or any(
                    not isinstance(terms.get(kind), str) or not terms[kind].strip()
                    for kind in ("problem", "activity")
                ):
                    errors["search_phrases"] = (
                        f"Supply problem and activity phrases for {language}."
                    )
                    break
    return errors
