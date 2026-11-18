"""Choose an unexecuted, compiled anchor for durable question options."""
from copy import deepcopy

from railway_engine.ask.compile import apply_patch
from .offers import offer, proof
from .ports import TurnFailure


def exact_patch(before, after):
    """Reject changes the frozen null-preserving merge dialect cannot express."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return deepcopy(after)
    if set(before) - set(after):
        raise ValueError('The field-merge dialect cannot remove object members.')
    patch = {}
    for key, value in after.items():
        if key not in before:
            patch[key] = deepcopy(value)
        elif before[key] != value:
            patch[key] = exact_patch(before[key], value)
    if apply_patch(before, patch) != after:
        raise ValueError('Patch does not reproduce the compiled reading.')
    return patch


def question_offers(candidates):
    """No request is executed merely to show choices; each choice has coverage."""
    for anchor in candidates:
        pipeline = anchor['frozen'].pipeline
        offers, seen = [], set()
        for candidate in candidates:
            checked = candidate['frozen'].pipeline
            if checked.sha256 in seen:
                continue
            try:
                patch = exact_patch(pipeline.ask, checked.ask)
                evidence = proof(patch, checked)
            except ValueError:
                continue
            seen.add(checked.sha256)
            offers.append(offer('question_option', candidate['label'], patch, [evidence]))
            if len(offers) == 4:
                break
        if len(offers) >= 2:
            return pipeline, offers
    raise TurnFailure('UNSUPPORTED_FEATURE', 'These choices cannot be saved as compatible edits. Please state the desired scope in a new question.')
