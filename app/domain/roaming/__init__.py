"""Roaming visibility: which apps show each customer's charger (ROAMING_VISIBILITY_PLAN.md).

    apps.py      the apps we may look in - a code registry, every app off until
                 a person records its terms and switches it on (a reviewable diff)
    match.py     pure: does this app's listing show this customer charger?
    changes.py   pure: one label per charger and app, and what changed when

Nothing here fetches anything. The sweep (plan Step 3) reads listings the
existing jobs already collected, behind ``ROAMING_SWEEP_ENABLED``.
"""
