"""养成事件接入既有智能陪伴；此处不再维护独立额度或模型线程。"""


class DynamicRemarks:
    def __init__(self, coordinator):
        self.c = coordinator
        self.closed = False

    def request(self, event, fallback):
        smart = getattr(self.c.theme.controller, 'smart', None)
        if self.closed or smart is None or self.c.theme._busy():
            return False
        return smart.request_care(event, fallback)

    def close(self):
        self.closed = True
