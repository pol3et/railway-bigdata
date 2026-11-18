"""Capability-specific legacy triggers/guidance; deleted by PR C4."""
import re


def refusal(reason, coverage, question=""):
    from railway_engine.catalogue.service import _contains
    desired_frequency = 'Q' if re.search(r'quarter|\d{4}-Q[1-4]', question, re.I) else 'A'
    def rank(measure):
        matches = [len(term.split()) for term in measure['terms'] if _contains(question, term)]
        return (max(matches, default=0), measure['frequency'] == desired_frequency)
    candidates = [m for m in coverage['measures'] if m['examples']]
    if not candidates:
        return reason + ' No answerable native examples are currently available.'
    closest = max(candidates, key=rank)
    spans = '; '.join(f"{geo}: {span['from']}–{span['to']}" for geo, span in list(sorted(closest['countries'].items()))[:3])
    return (reason + f" Available: {closest['label']} ({closest['unit']}), native {closest['frequency']}; {spans}."
            + ' Try: ' + closest['examples'][0] + '. Ask “What can I research?” for all loaded measures, countries, periods and sources.')
