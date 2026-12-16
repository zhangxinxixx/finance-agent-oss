"""Assert a derived serving body without weakening typed financial equality."""
from copy import deepcopy
import json

from apps.analysis.options.persistence import get_structure_result
from database.queries.cme_serving import get_serving_document


def assert_serving_snapshot_matches_typed(session, result_id, exported):
    document = get_serving_document(session, result_id=result_id, kind='snapshot')
    assert document is not None
    served = json.loads(document.body_text)
    assert served == json.loads(json.dumps(exported))
    assert served['snapshot_id'] == result_id
    assert served['presentation']['version'] == 'cme-presentation.v2'
    core = deepcopy(served)
    core.pop('snapshot_id')
    core.pop('presentation')
    for exposure in core.get('exposure', {}).values():
        exposure.pop('total_vega', None)
        exposure.pop('total_theta', None)
    assert core == json.loads(json.dumps(get_structure_result(session, result_id)))
    return served
