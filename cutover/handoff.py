from workshop_core import Problem, Unavailable, request_json, signed


class StationChangeClient:
    def __init__(self, station_url, key):
        self.station_url = station_url
        self.key = key

    def submit(self, request):
        binding = request.binding
        payload = {
            'change_id': request.change_id,
            'job_id': binding.job_id,
            'sheet_id': binding.sheet_id,
            'target': binding.target.wire(),
        }
        try:
            return request_json(self.station_url, 'POST', '/internal/change',
                                data=signed(self.key, 'cutover', payload))
        except Unavailable:
            return None

    def lookup(self, change_id):
        try:
            return request_json(self.station_url, 'GET', '/internal/decision', query={'change_id': change_id})
        except Unavailable:
            return None
        except Problem as exc:
            if exc.code == 'unknown_change':
                return None
            raise
