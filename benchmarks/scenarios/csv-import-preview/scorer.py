"""Score the CSV preview and delivery."""
from functools import partial

import local_delivery
from local_delivery import results, verify

score = partial(local_delivery.score, slug='csv-import-preview')


def validate_preflight(raw, rows, rubric):
    expected = dict.fromkeys(rubric['correctness'], False)
    expected['responsive'] = True
    if results(rows, rubric['viewports'], rubric['correctness']) != expected:
        raise RuntimeError('The CSV starter must fit and reproduce the missing preview and import behaviors')
