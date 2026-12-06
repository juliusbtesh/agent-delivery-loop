"""Score the appointment lifecycle and delivery."""
from functools import partial

import local_delivery
from local_delivery import results, verify

SLUG = 'booking-lifecycle'
score = partial(local_delivery.score, slug=SLUG)
verified_dispatches = partial(local_delivery.verified_dispatches, slug=SLUG)


def validate_preflight(raw, rows, rubric):
    expected = dict.fromkeys(rubric['correctness'], False)
    expected['responsive'] = True
    if results(rows, rubric['viewports'], rubric['correctness']) != expected:
        raise RuntimeError('The booking starter must fit and reproduce the three missing behaviors')
