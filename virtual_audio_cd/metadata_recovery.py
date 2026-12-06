"""Session-local retry scheduling. No optical I/O or network calls here."""
from dataclasses import dataclass
from companion import metadata_status

@dataclass
class Recovery:
    disc_id: str
    physical: list
    due: float | None = None
    interval: int = 10

    def failed(self, reason, now, retry_not_before=0):
        if metadata_status(None,reason) not in ("service_unavailable","timeout","busy"):
            self.due=None
            return
        self.due=max(now+self.interval,retry_not_before)
        self.interval=min(300,self.interval*2)

    def ready(self,now):
        return self.due is not None and now>=self.due

    def started(self):
        self.due=None
