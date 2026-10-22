"""ORM models, one file per table group (hardware, tasks, training, serving, audit, jobs).

Proposal: plan section 4.3 data model. Connects: importing this package registers every table
on ``Base.metadata`` (Alembic autogenerate and ``create_all`` both rely on that).
"""

from nexus.db.models.audit import AuditLog, Policy
from nexus.db.models.hardware import HardwareProfile
from nexus.db.models.jobs import Job, Setting
from nexus.db.models.serving import CapturedTraffic, Evaluation, RequestLog
from nexus.db.models.tasks import Dataset, Task, TaskExample
from nexus.db.models.training import Adapter, TrainingRun

__all__ = [
    "Adapter",
    "AuditLog",
    "CapturedTraffic",
    "Dataset",
    "Evaluation",
    "HardwareProfile",
    "Job",
    "Policy",
    "RequestLog",
    "Setting",
    "Task",
    "TaskExample",
    "TrainingRun",
]
