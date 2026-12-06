"""Score the contract game and delivery."""
from functools import partial

import local_delivery
from local_delivery import results, verify

score = partial(local_delivery.score, slug='tiny-contract-game')


def validate_preflight(raw, rows, rubric):
    expected = dict.fromkeys(rubric['correctness'], False)
    expected['responsive'] = True
    if results(rows, rubric['viewports'], rubric['correctness']) != expected:
        raise RuntimeError('The contract starter must fit and reproduce the missing lifecycle behavior')
